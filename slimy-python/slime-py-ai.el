;;; slime-py-ai.el --- AI integrations  -*- lexical-binding: t; -*-

;; Copyright (C) 2026  Scott Zimmermann

;; Author: Scott Zimmermann <sczi@disroot.org>
;; Keywords: internal

;;; Commentary:

;; AI integrations

;;; Code:

(require 'slime)
(require 'slime-repl)
(require 'slime-py-common)
(require 'opencode)
(require 'python)
(require 'seq)
(require 'visual-wrap)

(defvar slime-py--mcp-server-available 'uninitialized)

(defun slime-py--mcp-server-available-p ()
  "Return if Swanky Python is running MCP server."
  (when (eq 'uninitialized slime-py--mcp-server-available)
    (setf slime-py--mcp-server-available
          (slime-eval '(server:mcp-server-available-p))))
  slime-py--mcp-server-available)

(defun slime-py--mcp-cleanup-session (id)
  "Cleanup python references when opencode session ID is deleted."
  (when (slime-connected-p)
    (slime-eval-async `(mcp-server:cleanup-session ,id))))

(add-hook 'opencode-session-deleted-functions 'slime-py--mcp-cleanup-session)

(defconst slime-py--definition-types
  '("function_definition" "class_definition" "decorated_definition"))

(defun slime-py--first-line (node)
  "Return the line NODE starts on."
  (line-number-at-pos (treesit-node-start node)))

(defun slime-py--last-line (node)
  "Return the line NODE ends on."
  (line-number-at-pos (treesit-node-end node)))

(defun slime-py--opencode-touched-statements (statements range)
  "Return the STATEMENTS touched by edited line RANGE.
A deletion, or an edit leaving only blank lines and comments, may have
removed the end of the statement before it or the decorator of the one
after it.  Those are only touched if they're definitions, since
redefining is harmless but re-running an assignment could reset state."
  (pcase-let* ((`(,start . ,end) range)
               (overlapping (seq-filter
                             (lambda (node)
                               (and (<= (slime-py--first-line node) (or end start))
                                    (<= start (slime-py--last-line node))))
                             statements)))
    (if (and end overlapping)
        overlapping
      (seq-filter (lambda (node)
                    (or (< (slime-py--first-line node) start
                           (1+ (slime-py--last-line node)))
                        (member (treesit-node-type node) slime-py--definition-types)))
                  (append (last (seq-filter (lambda (node)
                                              (< (slime-py--first-line node) start))
                                            statements))
                          overlapping)))))

(defun slime-py--opencode-edited-statements (ranges)
  "Return the top-level statements touched by line RANGES, in buffer order."
  (let* ((statements (seq-remove (lambda (node) (equal "comment" (treesit-node-type node)))
                                 (treesit-node-children (treesit-buffer-root-node) t)))
         (touched (mapcan (apply-partially #'slime-py--opencode-touched-statements
                                           statements)
                          ranges)))
    (seq-filter (lambda (node) (memq node touched)) statements)))

(defun slime-py--opencode-with-python-file-buffer (file function)
  "Call FUNCTION in FILE's buffer after reloading it from disk."
  (when (file-exists-p file)
    (let ((buffer (find-file-noselect file)))
      (with-current-buffer buffer
        (revert-buffer t t)
        (unless (derived-mode-p 'python-ts-mode)
          (python-ts-mode))
        (funcall function)))))

(defun slime-py--opencode-eval (form session-id)
  "Evaluate FORM in the current buffer's module as an AI request.
It doesn't prompt or open the debugger, its error is sent to SESSION-ID,
the opencode session whose edit it's evaluating."
  (run-hooks 'slime-transcript-start-hook)
  (slime-rex () (form (concat "ai-request:" (slime-py-find-buffer-package)))
    ((:ok value)
     (run-hooks 'slime-transcript-stop-hook)
     (when value
       (slime-display-eval-result value)))
    ((:abort condition)
     (run-hooks 'slime-transcript-stop-hook)
     (message "Error evaluating opencode edit: %s" condition)
     (opencode-report-edit-error session-id condition))))

(defun slime-py--opencode-eval-statements (statements session-id)
  "Evaluate STATEMENTS of the current file in order, in a single request.
Separate requests would run concurrently, in different threads.  Errors
are sent to SESSION-ID."
  (when statements
    (slime-py--opencode-eval
     `(swank:eval-regions
       ',(mapcar (lambda (node)
                   (pcase-let ((`(,beg . ,end) (slime-py--node-region node)))
                     (list (buffer-substring-no-properties beg end)
                           (line-number-at-pos beg t))))
                 statements)
       ,(buffer-file-name))
     session-id)))

(defun slime-py--opencode-reeval-python-file (file ranges session-id)
  "Re-evaluate Python FILE regions edited by opencode SESSION-ID.
RANGES is from `opencode-file-edited-functions'.  If RANGES is nil,
load the whole file.  Errors are sent to SESSION-ID."
  (when (and (slime-connected-p)
             (string-suffix-p ".py" file))
    (condition-case err
        (slime-py--opencode-with-python-file-buffer
         file
         (lambda ()
           (if ranges
               (slime-py--opencode-eval-statements
                (slime-py--opencode-edited-statements ranges) session-id)
             (slime-py--opencode-eval `(swank:load-file ,(buffer-file-name))
                                      session-id))))
      (error
       (message "Error re-evaluating %s after opencode edit: %s"
                file (error-message-string err))
       (opencode-report-edit-error
        session-id (format "Error re-evaluating %s: %s"
                           file (error-message-string err)))))))

(add-hook 'opencode-file-edited-functions 'slime-py--opencode-reeval-python-file)

(defun slime-py--opencode-plan-agent ()
  "Return the plan agent for the current opencode session buffer."
  (or (seq-find (lambda (agent)
                  (string= "plan" (alist-get 'id agent)))
                opencode-session-agents)
      (user-error "No opencode plan agent found")))

(defun slime-py--image-files (images)
  "Decode IMAGES, a list of base64 strings, into opencode prompt attachments.
Each attachment is a cons (data . BYTES)."
  (mapcar (lambda (image) (cons 'data (base64-decode-string image))) images))

(defun slime-py--opencode-plan-session (title prompt seed-form prefix &optional files)
  "Create a plan-mode opencode session titled TITLE with initial PROMPT.
SEED-FORM is called with the session id and returns a form to evaluate
in swank to seed the session's python globals.  If PREFIX, prompt for
the model and variant to use.  FILES are attached to PROMPT, as for
`opencode-new-session'."
  (unless (slime-py--mcp-server-available-p)
    (user-error "Swanky Python MCP support is not available"))
  (let ((opencode-open-same-window nil))
    (opencode-new-session
     :title title
     ;; Synchronous, so the session is set up before PROMPT is sent
     :callback (lambda (session)
                 (slime-eval (funcall seed-form (alist-get 'id session)))
                 (setq opencode-session-agent (slime-py--opencode-plan-agent))
                 (when prefix
                   (opencode-select-model)
                   (when (alist-get 'variants (opencode--current-model))
                     (opencode-select-variant))))
     :initial-prompt prompt
     :files files)))

(defun slime-py-autodebug (prefix)
  "Create a plan-mode opencode session to diagnose the current SLDB exception.
If called with PREFIX, will prompt for the model and variant to use."
  (interactive "P")
  (unless (derived-mode-p 'sldb-mode)
    (user-error "Run this command from an SLDB backtrace buffer"))
  (unless (numberp slime-current-thread)
    (user-error "No current SLDB thread"))
  (let ((thread slime-current-thread))
    (slime-py--opencode-plan-session
     (format "debugging %s" (car (string-lines (car sldb-condition))))
     (slime-eval '(ai:autodebug-prompt))
     (lambda (id) `(mcp-server:seed-autodebug-context ,id ,thread))
     prefix)))

(defun slime-py-ai-inspector-view (description &optional prefix)
  "Create a plan-mode opencode session to write an inspector view.
DESCRIPTION describes the view wanted for the inspected object.
If called with PREFIX, will prompt for the model and variant to use."
  (interactive
   (progn
     (unless (derived-mode-p 'slime-inspector-mode)
       (user-error "Run this command from a slime inspector buffer"))
     (list (read-string "Describe the view: ") current-prefix-arg)))
  (slime-py--opencode-plan-session
   (format "inspector view: %s" description)
   (slime-eval `(ai:inspector-view-prompt ,description))
   (lambda (id) `(mcp-server:seed-inspector-context ,id))
   prefix))

(defun slime-py-ai-inspector-question (question &optional prefix)
  "Create a plan-mode opencode session to answer QUESTION.
QUESTION is about the object currently being inspected.
If called with PREFIX, will prompt for the model and variant to use."
  (interactive
   (progn
     (unless (derived-mode-p 'slime-inspector-mode)
       (user-error "Run this command from a slime inspector buffer"))
     (list (read-string "Question: ") current-prefix-arg)))
  (pcase-let ((`(,prompt ,images)
               (slime-eval `(ai:inspector-question-prompt ,question))))
    (slime-py--opencode-plan-session
     (format "inspector question: %s" question)
     prompt
     (lambda (id) `(mcp-server:seed-inspector-context ,id))
     prefix
     (slime-py--image-files images))))

;;; AI Explanation inspector view

(defcustom slime-py-ai-explanation-model nil
  "Model for the AI Explanation inspector view.
An alist of `providerID' and `id', and optionally `variant', or nil to
use the plan agent's model.

For example:
(setopt slime-py-ai-explanation-model
        \\='((providerID . \"claude-agent\")
          (id . \"sonnet\")
          (variant . \"low\")))"
  :type '(choice (const :tag "Plan agent's model" nil)
          (alist :key-type symbol :value-type string))
  :group 'slime-py)

(defvar-local slime-py--ai-explanation-run nil
  "The run explaining the object in this inspector buffer.")

(defun slime-py--render-markdown (text)
  "Return Markdown TEXT fontified, with its markup hidden.
Wrapped lines are indented to match the start of their paragraph or list item."
  (with-temp-buffer
    (insert text)
    (delay-mode-hooks (markdown-ts-view-mode))
    (font-lock-ensure)
    (visual-wrap-prefix-function (point-min) (point-max))
    (buffer-string)))

(defun slime-py--insert-ai-explanation (prompt state-id text images)
  "Insert Markdown TEXT, or if it's empty the answer to PROMPT once it's done.
IMAGES are base64 encoded, and attached to PROMPT.
The answer is then saved for the inspector state with STATE-ID."
  (visual-line-mode)
  (add-hook 'kill-buffer-hook #'slime-py--cancel-ai-explanation nil t)
  (cond
   ((not (string-empty-p text)) (insert (slime-py--render-markdown text)))
   ((not (slime-py--mcp-server-available-p))
    (insert "Swanky Python MCP support is not available"))
   (t
    (let* ((buffer (current-buffer))
           (start (point-marker))
           (show (lambda (text)
                   (with-current-buffer buffer
                     (let ((inhibit-read-only t))
                       (save-excursion
                         (delete-region start (point-max))
                         (goto-char start)
                         (insert text)))))))
      (insert "Generating…")
      (setq slime-py--ai-explanation-run
            (opencode-run-prompt
             prompt
             :files (slime-py--image-files images)
             :agent "plan"
             :model slime-py-ai-explanation-model
             :title "inspector explanation"
             ;; Synchronous, so the object is available before PROMPT is sent
             :callback (lambda (id)
                         (with-current-buffer buffer
                           (slime-eval `(mcp-server:seed-inspector-context ,id))))
             :on-done (lambda (answer)
                        (funcall show (if (string-empty-p answer)
                                          "No explanation was given"
                                        (slime-py--render-markdown answer)))
                        (with-current-buffer buffer
                          (slime-eval-async
                              `(inspector:set-explanation ,state-id ,answer))))
             :on-error (lambda (error-msg)
                         (funcall show (concat "Error: " error-msg)))))))))

(defun slime-py--cancel-ai-explanation ()
  "Cancel the explanation in progress in this inspector buffer, if any."
  (when slime-py--ai-explanation-run
    (opencode-cancel-run slime-py--ai-explanation-run)
    (setq slime-py--ai-explanation-run nil)))

(defun slime-py--reset-ai-explanation (&rest _)
  "Cancel the explanation in progress, as the inspector's contents get replaced."
  (when-let* ((buffer (get-buffer (slime-buffer-name :inspector))))
    (with-current-buffer buffer
      (slime-py--cancel-ai-explanation)
      (unless (bound-and-true-p global-visual-line-mode)
        (visual-line-mode -1))
      (slime-set-truncate-lines))))

(advice-add 'slime-open-inspector :before 'slime-py--reset-ai-explanation)

(defun slime-py-set-repl-to-opencode-session ()
  "Set the repl to the globals used for the current OpenCode session.
Use slime-repl-pop-package to restore the previous package."
  (interactive)
  (unless (derived-mode-p 'opencode-session-mode)
    (user-error "Not in an OpenCode session"))
  (let ((original-package (slime-lisp-package)))
    (slime-repl-set-package (format "OpenCode [%s]" opencode-session-id))
    (slime-switch-to-output-buffer)
    (push original-package slime-repl-package-stack)))

(defface slime-py-opencode-banner
  '((t :inherit markdown-ts-code-block-markup-hidden :extend nil))
  "Background of the Swanky Python banner in OpenCode sessions."
  :group 'slime-py)

(add-to-list 'opencode-code-block-languages-without-background 'slime-py-banner)

(defun slime-py--opencode-logo (oldfun)
  "Use `slime-py-repl-banner' when slime is connected.
Calls OLDFUN when slime isn't connected."
  (if (slime-connected-p)
      ;; Fence it so Markdown font-lock doesn't interpret the ASCII art.
      (opencode--output (concat (opencode--fenced-block
                                 (with-temp-buffer
                                   (slime-py-repl-banner)
                                   (buffer-string))
                                 "slime-py-banner")
                                "\n\n"))
    (funcall oldfun)))

(advice-add 'opencode-insert-logo :around 'slime-py--opencode-logo)

(opencode-define-tool-formatter "swanky_python_execute_python"
  (concat "🐍 swanky_python_execute_python:\n"
          (opencode--fenced-block .code "python")))

(provide 'slime-py-ai)
;;; slime-py-ai.el ends here
