;;; slime-py-ai.el --- AI integrations  -*- lexical-binding: t; -*-

;; Copyright (C) 2026  Scott Zimmermann

;; Author: Scott Zimmermann <sczi@disroot.org>
;; Keywords: internal

;;; Commentary:

;; AI integrations

;;; Code:

(require 'slime)
(require 'slime-repl)
(require 'opencode)
(require 'seq)

(defvar slime-py--dir)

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

(defun slime-py--opencode-logo (oldfun)
  "Use `slime-py-repl-banner' when slime is connected.
Calls OLDFUN when slime isn't connected."
  (declare-function slime-py-repl-banner "slime-py")
  (if (slime-connected-p)
      (opencode--output (with-temp-buffer
                          (slime-py-repl-banner)
                          (buffer-string)))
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

(provide 'slime-py-ai)
;;; slime-py-ai.el ends here
