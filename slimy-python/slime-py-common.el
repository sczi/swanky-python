;;; slime-py-common.el --- Common utilities for slime-py -*- lexical-binding: t; -*-

;; Copyright (C) 2026  Scott Zimmermann

;; Author: Scott Zimmermann <sczi@disroot.org>
;; Keywords: internal

;;; Commentary:

;; Common code shared through the package

;;; Code:

(require 'python)
(require 'slime)

(defconst slime-py--dir (file-name-directory load-file-name))

(defun slime-py--beginning-of-decorators ()
  "Navigate to the start of a group of decorators."
  (unless (bobp)
    (forward-line -1)
    (while (eq ?@ (char-after))
      (forward-line -1))
    (forward-line)))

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
                     'font-lock-face blue))
                   ((< lineno 20)
                    (save-excursion
                      (backward-word)
                      (forward-whitespace -1)
                      (put-text-property
                       (line-beginning-position) (point)
                       'font-lock-face blue)
                      (put-text-property
                       (point) (line-end-position)
                       'font-lock-face yellow)))
                   (t (put-text-property
                       (line-beginning-position) (line-end-position)
                       'font-lock-face yellow)))
             (insert "\n"))))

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

(defun slime-py--goto-statement-start ()
  "Move to the start of the current logical Python statement."
  (python-nav-beginning-of-statement)
  (when-let* ((opening-block (python-info-dedenter-opening-block-position)))
    (goto-char opening-block)
    (python-nav-beginning-of-statement)))

(defun slime-py--goto-top-level-statement ()
  "Move point to the top-level statement containing point."
  (slime-py--goto-statement-start)
  (let ((previous nil))
    (while (progn
             (setq previous (point))
             (ignore-errors
               (python-nav-backward-up-list))
             (/= previous (point)))
      (slime-py--goto-statement-start))))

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
