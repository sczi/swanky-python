;;; slime-py-ai-ui.el --- UI for interacting with Swanky Python AI  -*- lexical-binding: t; -*-

;;; Commentary:

;; This implements the UI for interacting with the Swanky Python AI

;;; Code:

(defvar slime-py-ai-buffer-name "*Swanky AI*"
  "Name of the buffer used to display AI interactions.")

(defface slime-py-ai-code-margin-face
  '((t :inherit outline-5 :height reset))
  "Face for AI-generated code margin highlights.")

(defface slime-py-ai-output-margin-face
  '((t :inherit outline-6 :height reset))
  "Face for Python output margin highlights.")

(defface slime-py-ai-prompt-margin-face
  '((t :inherit outline-1 :height reset))
  "Face for user prompt margin highlights.")

(define-derived-mode slime-py-ai-mode special-mode "Slime-Py-AI"
  "Major mode for displaying Swanky Python AI interactions."
  (setq-local left-margin-width (max left-margin-width 1)
              truncate-lines nil)
  (visual-line-mode 1))

(defun slime-py-ai-buffer ()
  "Return the AI interaction buffer, creating it if necessary."
  (interactive)
  (let ((buffer (generate-new-buffer slime-py-ai-buffer-name)))
    (with-current-buffer buffer
      ;; needs to set up left-margin before switch-to-buffer
      (slime-py-ai-mode))
    (switch-to-buffer buffer)
    buffer))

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

(defun slime-py-ai--insert (buffer text &optional face)
  "Insert TEXT into BUFFER, optionally margin-highlighted with FACE."
  (unless (string-empty-p text)
    (with-current-buffer buffer
      (let ((inhibit-read-only t)
            (start (point-max)))
        (goto-char (point-max))
        (insert (string-trim text))
        (when face
          (slime-py-ai--add-margin start (point) face))
        (insert "\n\n")))))

(defun slime-py-ai--display-prompt (buffer prompt)
  "Display the initial user PROMPT in BUFFER."
  (with-current-buffer buffer
    (let ((inhibit-read-only t))
      (erase-buffer)
      (remove-overlays)
      (let ((start (point)))
        (insert (string-trim prompt))
        (slime-py-ai--add-margin start (point)
                                 'slime-py-ai-prompt-margin-face)
        (insert "\n\n")))))

(provide 'slime-py-ai-ui)
;;; slime-py-ai-ui.el ends here
