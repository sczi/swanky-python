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

(defun slime-py-logo ()
  "Draw ascii python logo."
  (let ((logo "\
                   _.gj8888888lkoz.,_
                d888888888888888888888b,
               j88P\"\"V8888888888888888888
               888    8888888888888888888
               888baed8888888888888888888
               88888888888888888888888888
                            8888888888888
    ,ad8888888888888888888888888888888888  888888be,
   d8888888888888888888888888888888888888  888888888b,
  d88888888888888888888888888888888888888  8888888888b,
 j888888888888888888888888888888888888888  88888888888p,
j888888888888888888888888888888888888888'  8888888888888
8888888888888888888888888888888888888^\"   ,8888888888888
88888888888888^'                        .d88888888888888
8888888888888\"   .a8888888888888888888888888888888888888
8888888888888  ,888888888888888888888888888888888888888^
^888888888888  888888888888888888888888888888888888888^
 V88888888888  88888888888888888888888888888888888888Y
  V8888888888  8888888888888888888888888888888888888Y
   `\"^8888888  8888888888888888888888888888888888^\"'
               8888888888888
               88888888888888888888888888
               8888888888888888888P\"\"V888
               8888888888888888888    888
               8888888888888888888baed88V
                `^888888888888888888888^
                  `'\"^^V888888888V^^'")
        (blue '(:foreground "#4584b6" :weight bold))
        (yellow '(:foreground "#ffde57" :weight bold)))
    (cl-loop for line in (string-lines logo)
             for lineno from 0
             do (insert line)
             (cond ((< lineno 7)
                    (put-text-property
                     (line-beginning-position) (line-end-position)
                     'face blue))
                   ((< lineno 20)
                    (save-excursion
                      (backward-word)
                      (forward-whitespace -1)
                      (put-text-property
                       (line-beginning-position) (point)
                       'face blue)
                      (put-text-property
                       (point) (line-end-position)
                       'face yellow)))
                   (t (put-text-property
                       (line-beginning-position) (line-end-position)
                       'face yellow)))
             (insert "\n"))))

(defconst slime-py--dir (file-name-directory load-file-name))

(defun slime-py-snake ()
  "Draw random ascii snake."
  (thread-first
    (with-temp-buffer
      (insert-file-contents (expand-file-name "snakes.txt" slime-py--dir))
      (buffer-string))
    (string-split "\n\n")
    seq-random-elt
    insert)
  (insert "\n"))

(defun slime-py-repl-banner ()
  "Draw something pretty before repl prompt."
  (let ((start (point)))
    (unless (bolp)
      (insert "\n"))
    (if (zerop (random 3))
        (slime-py-logo)
      (slime-py-snake))
    (insert (slime-random-words-of-encouragement))
    (let ((fill-column (cl-loop for line in (string-lines (buffer-string))
                                maximize (length line))))
      (center-line))
    (insert "\n")
    (add-text-properties start (point) '(field output))))

(provide 'slime-py-common)
;;; slime-py-common.el ends here
