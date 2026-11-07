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

(defun slime-py--opencode-code-line-p ()
  "Return non-nil when point is on a non-comment Python source line."
  (not (or (python-info-current-line-empty-p)
           (python-info-current-line-comment-p))))

(defun slime-py--opencode-search-code-line (step)
  "Move by STEP lines until a Python source line is found."
  (catch 'found
    (while t
      (when (slime-py--opencode-code-line-p)
        (throw 'found (point)))
      (when (if (> step 0) (eobp) (bobp))
        (throw 'found nil))
      (forward-line step))))

(defun slime-py--opencode-goto-nearby-code-line (line step)
  "Move to a code line near LINE, searching STEP first."
  (goto-char (point-min))
  (forward-line (1- line))

  (let ((origin (point)))
    (or (slime-py--opencode-search-code-line step)
        (progn
          (goto-char origin)
          (slime-py--opencode-search-code-line (- step))))))

(defun slime-py--opencode-goto-decorated-statement ()
  "Move from a decorator line to the statement it decorates."
  (while (looking-at-p "@")
    (python-nav-end-of-statement)
    (forward-line 1)
    (back-to-indentation)))

(defun slime-py--opencode-continuation-clause-p (indentation)
  "Return non-nil if point is at a continuation clause for INDENTATION."
  (and (= (current-indentation) indentation)
       (looking-at-p (rx (or "elif" "else" "except" "finally") symbol-end))))

(defun slime-py--opencode-end-of-top-level-statement ()
  "Move to the end of the current top-level Python statement."
  (if (not (python-info-statement-starts-block-p))
      (python-nav-end-of-statement)
    (let ((indentation (current-indentation))
          continue)
      (python-nav-end-of-block)
      (setq continue t)
      (while continue
        (let ((end (point)))
          (forward-line 1)
          (while (and (not (eobp))
                      (not (slime-py--opencode-code-line-p)))
            (forward-line 1))
          (back-to-indentation)
          (if (and (not (eobp))
                   (slime-py--opencode-continuation-clause-p indentation))
              (python-nav-end-of-block)
            (goto-char end)
            (setq continue nil)))))))

(defun slime-py--opencode-top-level-statement-start (line)
  "Return the start of the top-level statement at or before LINE."
  (save-excursion
    (when (slime-py--opencode-goto-nearby-code-line line -1)
      (slime-py--goto-top-level-statement)
      (when (fboundp 'slime-py--beginning-of-decorators)
        (slime-py--beginning-of-decorators))
      (point))))

(defun slime-py--opencode-top-level-statement-end (line)
  "Return the end of the top-level statement at or after LINE."
  (save-excursion
    (when (slime-py--opencode-goto-nearby-code-line line 1)
      (slime-py--goto-top-level-statement)
      (slime-py--opencode-goto-decorated-statement)
      (slime-py--opencode-end-of-top-level-statement)
      (point))))

(defun slime-py--opencode-range-region (range)
  "Return the expanded eval region for edited line RANGE."
  (let* ((start-line (car range))
         (end-line (or (cdr range) start-line))
         (start (slime-py--opencode-top-level-statement-start start-line))
         (end (slime-py--opencode-top-level-statement-end end-line)))
    (when (and start end)
      (cons start end))))

(defun slime-py--opencode-merge-regions (regions)
  "Return REGIONS sorted and merged by buffer position."
  (let (merged)
    (dolist (region (sort regions (lambda (a b) (< (car a) (car b))))
                    (nreverse merged))
      (if (and merged (<= (car region) (cdar merged)))
          (setcdr (car merged) (max (cdr region) (cdar merged)))
        (push (cons (car region) (cdr region)) merged)))))

(defun slime-py--opencode-with-python-file-buffer (file function)
  "Call FUNCTION in FILE's buffer after reloading it from disk."
  (when (file-exists-p file)
    (let ((buffer (find-file-noselect file)))
      (with-current-buffer buffer
        (revert-buffer t t)
        (unless (derived-mode-p 'python-base-mode)
          (python-mode))
        (funcall function)))))

(defmacro slime-py--run-with-autoconfirm (&rest body)
  "Run BODY automatically answering y to an y-or-no-p from swank."
  (declare (indent defun))
  `(let ((slime-find-buffer-package-function
          (lambda ()
            (concat "autoconfirm:" (slime-py-find-buffer-package)))))
     ,@body))

(defun slime-py--opencode-reeval-python-file (file ranges)
  "Re-evaluate Python FILE regions edited by opencode.
RANGES is from `opencode-file-edited-functions'.  If RANGES is nil,
compile and load the whole file."
  (when (and (slime-connected-p)
             (string-suffix-p ".py" file))
    (condition-case err
        (slime-py--opencode-with-python-file-buffer
         file
         (lambda ()
           (slime-py--run-with-autoconfirm
             (if ranges
                 (dolist (region (slime-py--opencode-merge-regions
                                  (delq nil (mapcar #'slime-py--opencode-range-region
                                                    ranges))))
                   (slime-eval-region (car region) (cdr region)))
               (slime-compile-and-load-file)))))
      (error
       (message "Error re-evaluating %s after opencode edit: %s"
                file (error-message-string err))))))

(add-hook 'opencode-file-edited-functions 'slime-py--opencode-reeval-python-file)

(defun slime-py--opencode-plan-agent ()
  "Return the plan agent for the current opencode session buffer."
  (or (seq-find (lambda (agent)
                  (string= "plan" (alist-get 'name agent)))
                opencode-session-agents)
      (user-error "No opencode plan agent found")))

(defun slime-py-autodebug (prefix)
  "Create a plan-mode opencode session to diagnose the current SLDB exception.
If called with PREFIX, will prompt for the model and variant to use."
  (interactive "P")
  (unless (derived-mode-p 'sldb-mode)
    (user-error "Run this command from an SLDB backtrace buffer"))
  (unless (numberp slime-current-thread)
    (user-error "No current SLDB thread"))
  (unless (slime-py--mcp-server-available-p)
    (user-error "Swanky Python MCP support is not available"))
  (let ((thread slime-current-thread)
        (prompt (slime-eval '(ai:autodebug-prompt))))
    (opencode-new-session
     :title (format "debugging %s" (car (string-lines (car sldb-condition))))
     :callback (lambda (session)
                 (slime-eval-async `(mcp-server:seed-autodebug-context ,(alist-get 'id session) ,thread)
                   (lambda (_)
                     (let ((buffer (opencode-open-session session)))
                       (with-current-buffer buffer
                         (setq opencode-session-agent (slime-py--opencode-plan-agent))
                         (when prefix
                           (opencode-select-model)
                           (opencode-select-variant))
                         (insert prompt)
                         (comint-send-input)))))))))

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

(defun slime-py--install-opencode--plugin ()
  "Install opencode plugin needed for Swanky Python MCP to work."
  (when (slime-py--mcp-server-available-p)
    (let ((plugin-path (expand-file-name "~/.config/opencode/plugins/inject-mcp-context.ts")))
      (unless (file-exists-p plugin-path)
        (if (y-or-n-p
             "Swanky Python MCP requires an opencode plugin to function, install it? ")
            (let ((plugin-src (expand-file-name "inject-mcp-context.ts" slime-py--dir)))
              (make-directory (file-name-directory plugin-path) t)
              (copy-file plugin-src plugin-path))
          (message "Required opencode plugin not installed: inject-mcp-context.ts")
          (slime-eval-async '(mcp-server:stop-mcp)))))))

(add-hook 'slime-connected-hook 'slime-py--install-opencode--plugin)

(opencode-define-tool-formatter "swanky_python_execute_python"
  (concat "🐍 swanky_python_execute_python:\n"
          (opencode--fenced-block .code "python")))

(provide 'slime-py-ai)
;;; slime-py-ai.el ends here
