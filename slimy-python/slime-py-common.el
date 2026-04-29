;;; slime-py-common.el --- Common utility functions for slime-py  -*- lexical-binding: t; -*-

;;; Commentary:

;; Common utility functions for slime-py

;;; Code:

(require 'slime)

(defun slime-py--fontify (string)
  "Fontify STRING as `font-lock-mode' does in Python mode."
  (with-temp-buffer
    (insert string)
    (delay-mode-hooks (python-mode))
    (font-lock-ensure)
    (goto-char (point-min))
    (when (re-search-forward "===> \\(\\(.\\|\n\\)*\\) <===" nil t)
      (let ((highlight (match-string 1)))
        (replace-match "")
        (slime-insert-propertized '(face eldoc-highlight-function-argument)
                                  highlight)))
    (buffer-string)))

(provide 'slime-py-common)
;;; slime-py-common.el ends here
