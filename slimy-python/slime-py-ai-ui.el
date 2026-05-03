;;; slime-py-ai-ui.el --- UI for interacting with Swanky Python AI  -*- lexical-binding: t; -*-

;;; Commentary:

;; This implements the UI for interacting with the Swanky Python AI

;;; Code:

(require 'comint)
(require 'gptel)
(require 'slime-py-common)
(require 'slime-presentations)

(defvar slime-py-ai-buffer-name "*Swanky AI*"
  "Name of the buffer used to display AI interactions.")

(defface slime-py-ai-code-margin-face
  '((t :inherit outline-5 :height reset))
  "Face for AI-generated code margin highlights.")

(defface slime-py-ai-output-margin-face
  '((t :inherit outline-6 :height reset))
  "Face for Python output margin highlights.")

(defface slime-py-ai-error-output-margin-face
  '((t :inherit error :height reset))
  "Face for Python error output margin highlights.")

(defface slime-py-ai-prompt-margin-face
  '((t :inherit outline-1 :height reset))
  "Face for user prompt margin highlights.")

(defface slime-py-ai-reasoning-margin-face
  '((t :inherit outline-2 :height reset))
  "Face for user prompt margin highlights.")

(defvar-local slime-py-ai--busy nil
  "Non-nil while the AI is processing a request in this buffer.")

(defvar-local slime-py-ai--title-requested nil
  "Non-nil once an AI title has been requested for this buffer.")

(defvar-local slime-py-ai--session-id nil
  "Unique id for this session buffer.")

(defvar slime-py-ai-mode-map
  (define-keymap
    "C-c C-c" 'gptel-abort
    "C-c C-v" slime-presentation-command-map))

(define-derived-mode slime-py-ai-mode comint-mode "Slime-Py-AI"
  "Major mode for displaying Swanky Python AI interactions."
  (setq-local comint-input-sender #'slime-py-ai--send-input
              comint-use-prompt-regexp nil
              mode-line-process '(:eval (slime-py-ai--mode-line-process))
              left-margin-width (max left-margin-width 1)
              slime-py-ai--session-id (symbol-name (gensym))
              truncate-lines nil)
  (font-lock-mode -1)
  (visual-line-mode 1))

(defun slime-py-ai--mode-line-process ()
  "Return AI status and model for the mode line."
  (format "[%s] %s  "
          gptel-model
          (if slime-py-ai--busy "⏳" "🚀")))

(declare-function slime-py-ai-request "slime-py-ai")
(declare-function slime-py-ai-title-after-first-prompt "slime-py-ai")

(declare-function slime-py-ai--record-message "slime-py-ai.el")

(defun slime-py-ai--send-input (_proc string)
  "Send STRING from the current AI comint buffer to the LLM."
  (when slime-py-ai--busy
    (user-error "AI request is already running"))
  (if (string-blank-p string)
      (progn
        (slime-py-ai--output "\n")
        (slime-py-ai--show-prompt))
    (setq slime-py-ai--busy t)
    (slime-py-ai--add-margin comint-last-input-start
                             comint-last-input-end
                             'slime-py-ai-prompt-margin-face)
    (slime-py-ai--output "\n")
    (unless slime-py-ai--title-requested
      (setq slime-py-ai--title-requested t)
      (slime-py-ai-title-after-first-prompt (current-buffer) string))
    (slime-py-ai--record-message (current-buffer) 'prompt string)
    (slime-py-ai-request 1 (current-buffer))
    (setq slime-py-ai--busy t)))

(defun slime-py-ai ()
  "Create and return an AI interaction buffer."
  (interactive)
  (let ((buffer (generate-new-buffer slime-py-ai-buffer-name)))
    (with-current-buffer buffer
      ;; needs to set up left-margin before switch-to-buffer
      (slime-py-ai-mode)
      (let ((proc (start-process "swanky-ai" buffer nil)))
        (set-process-query-on-exit-flag proc nil)
        (add-hook 'kill-buffer-hook
                  (lambda ()
                    (when (get-buffer-process (current-buffer))
                      (delete-process)))
                  nil t))
      (let ((banner (with-temp-buffer
                      (slime-py-repl-banner)
                      (buffer-string))))
        (slime-py-ai--output (concat banner "\n")))
      (slime-py-ai--show-prompt))
    (switch-to-buffer buffer)
    buffer))

(defun slime-py-ai--process ()
  "Return the current AI buffer process."
  (or (get-buffer-process (current-buffer))
      (error "Current buffer has no AI process")))

(defun slime-py-ai--process-position ()
  "Return the current AI process marker position."
  (marker-position (process-mark (slime-py-ai--process))))

(defun slime-py-ai--margin (face)
  "Return a left margin marker using FACE."
  (propertize " " 'display
              `((margin left-margin)
                ,(propertize "▎" 'face face))))

(defun slime-py-ai--add-margin (start end face)
  "Display a margin from START to END using FACE."
  (when (< start end)
    (let ((ov (make-overlay start end))
          (margin (slime-py-ai--margin face)))
      (overlay-put ov 'line-prefix margin)
      (overlay-put ov 'wrap-prefix margin))))

(defun slime-py-ai--output (text)
  "Insert TEXT as comint output in the current AI buffer."
  (comint-output-filter (slime-py-ai--process) text))

(defun slime-py-ai--insert (buffer text &optional face)
  "Insert TEXT into BUFFER, optionally margin-highlighted with FACE."
  (when (and (stringp text) (not (string-empty-p text)))
    (with-current-buffer buffer
      (let ((start (slime-py-ai--process-position)))
        (slime-py-ai--output (string-trim text))
        (when face
          (slime-py-ai--add-margin start (slime-py-ai--process-position) face))
        (slime-py-ai--output "\n\n")))))

(defun slime-py-ai--show-prompt ()
  "Display a new AI prompt."
  (let ((start (slime-py-ai--process-position)))
    (slime-py-ai--output (propertize "> " 'invisible t))
    (goto-char (point-max))
    (slime-py-ai--add-margin
     start (slime-py-ai--process-position) 'slime-py-ai-prompt-margin-face)))

(provide 'slime-py-ai-ui)
;;; slime-py-ai-ui.el ends here
