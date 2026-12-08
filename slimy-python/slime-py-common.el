;;; slime-py-common.el --- Common utilities for slime-py -*- lexical-binding: t; -*-

;; Copyright (C) 2026  Scott Zimmermann

;; Author: Scott Zimmermann <sczi@disroot.org>
;; Keywords: internal

;;; Commentary:

;; Common code shared through the package

;;; Code:

(require 'python)
(require 'slime)
(require 'slime-repl)
(require 'treesit)

(defconst slime-py--dir (file-name-directory load-file-name))

;;; Source files

(defun slime-py--file-buffer (python-file)
  "Return the buffer visiting PYTHON-FILE, a filename from python, or nil."
  (find-buffer-visiting (slime-from-lisp-filename python-file)))

(defun slime-py--goto-line (line)
  "Go to the start of LINE of the widened buffer.
Callers should wrap this in `save-excursion' and `save-restriction'."
  (widen)
  (goto-char (point-min))
  (forward-line (1- line)))

(defun slime-py--call-in-file-buffers (items fn)
  "Call FN with each of ITEMS, plists with a :file, in the buffer visiting it.
Skip those whose file isn't visited."
  (dolist (item items)
    (when-let* ((buffer (slime-py--file-buffer (plist-get item :file))))
      (with-current-buffer buffer
        (funcall fn item)))))

(defun slime-py--goto-location (location &optional where)
  "Push the definition stack and pop to LOCATION in WHERE."
  (if location
      (progn
        (slime-push-definition-stack)
        (slime-pop-to-location location where))
    (message "Definition not found.")))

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

(defun slime-py-find-buffer-package ()
  "Return the python module for current buffer."
  (if-let* ((filename (buffer-file-name)))
      ;; On the python side it will translate filename to module name.
      (slime-to-lisp-filename filename)
    (slime-lisp-package)))

(defun slime-py--node-type (node)
  "Return the type of NODE, or nil if NODE is nil."
  (and node (treesit-node-type node)))

(defun slime-py--node-up (pred)
  "Return the innermost node at point, or ancestor of it, satisfying PRED."
  (treesit-parent-until (treesit-node-at (point)) pred t))

(defun slime-py--with-decorators (node)
  "Return NODE's enclosing decorated_definition, or NODE if it has none."
  (let ((parent (treesit-node-parent node)))
    (if (equal "decorated_definition" (slime-py--node-type parent))
        parent
      node)))

(defun slime-py--parent-type-p (types)
  "Return a predicate true for nodes whose parent's type is in TYPES."
  (lambda (node)
    (member (slime-py--node-type (treesit-node-parent node)) types)))

(defun slime-py--statement ()
  "Return the innermost statement node at point."
  (slime-py--node-up (slime-py--parent-type-p '("module" "block"))))

(defun slime-py--top-level-statement ()
  "Return the top-level statement node at point."
  (slime-py--node-up (slime-py--parent-type-p '("module"))))

(defun slime-py--node-region (node)
  "Return (START . END) of NODE, with START at the beginning of its line.
In the repl, START is after the prompt."
  (cons (save-excursion
          (goto-char (treesit-node-start node))
          ;; unlike `pos-bol', this stops at the prompt's field
          (line-beginning-position))
        (treesit-node-end node)))

(defun slime-py--insert-result-comment (start end value)
  "Insert VALUE as a comment on the line after END.
It is indented like the line at START, the beginning of the evaluated code."
  (let ((indent (save-excursion (goto-char start) (current-indentation))))
    (push-mark)
    (goto-char end)
    (end-of-line)
    (dolist (line (string-lines value))
      (insert "\n" (make-string indent ?\s) "# " line))))

(defun slime-py--eval-region (start end &optional frame)
  "Evaluate the region from START to END, in debugger FRAME if non-nil.
In a file buffer the code is compiled with the file's name and line
numbers, so its source location refers to the file.  If the buffer has
unsaved changes, its text is sent too, to serve as the file's source
until it is saved.

With a negative prefix argument, save the result in the kill ring.  With
any other prefix argument, insert it as a comment after the region."
  (let ((form `(swank:eval-region
                ,(buffer-substring-no-properties start end)
                ,(buffer-file-name)
                ,(line-number-at-pos start t)
                ,frame
                ,(and (buffer-file-name)
                      (buffer-modified-p)
                      (save-restriction
                        (widen)
                        (buffer-substring-no-properties (point-min) (point-max)))))))
    (pcase current-prefix-arg
      ('nil (if frame
                (slime-eval-async form #'slime-display-eval-result)
              (slime-eval-with-transcript form)))
      ('- (slime-eval-async form
            (lambda (value)
              (kill-new (string-remove-prefix "=> " value))
              (message "Evaluation finished; pushed result to kill ring."))))
      (_ (let ((buffer (current-buffer))
               (start (copy-marker start))
               (end (copy-marker end)))
           (slime-eval-async form
             (lambda (value)
               (with-current-buffer buffer
                 (slime-py--insert-result-comment start end value))
               (set-marker start nil)
               (set-marker end nil))))))))

(defun slime-py--fontify (string)
  "Fontify STRING as `font-lock-mode' does in Python mode."
  (with-temp-buffer
    (insert string)
    (delay-mode-hooks (python-ts-mode))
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
