;;; slime-py.el --- SLIME support for python -*- lexical-binding: t; -*-

;; Copyright (C) 2025 Scott Zimmermann

;; This program is free software; you can redistribute it and/or modify
;; it under the terms of the GNU General Public License as published by
;; the Free Software Foundation, either version 3 of the License, or
;; (at your option) any later version.

;; This program is distributed in the hope that it will be useful,
;; but WITHOUT ANY WARRANTY; without even the implied warranty of
;; MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
;; GNU General Public License for more details.

;; You should have received a copy of the GNU General Public License
;; along with this program.  If not, see <http://www.gnu.org/licenses/>.

;;; Commentary:
;;; Code:

(require 'py-isort)
(require 'python)
(require 'sldb-source-eval)
(require 'slime)
(require 'slime-autodoc)
(require 'slime-help)
(require 'slime-presentations)
(require 'slime-repl)
(require 'transient)

(defun slime-eval-sexp-at-point ()
  "Eval the sexp the point is in."
  (interactive)
  (slime-interactive-eval (slime-sexp-at-point)))

(defun slime-highlight-sexp-at-point ()
  "Highlight the sexp at point."
  (cl-destructuring-bind (start . end)
      (slime-bounds-of-sexp-at-point)
    (slime-flash-region start end)))

(advice-add 'slime-eval-sexp-at-point :before 'slime-highlight-sexp-at-point)

(advice-add 'slime-eval-region :before 'slime-flash-region)

(defun slime-py--eval-nav (nav-beginning nav-end)
  "Evaluate the region between the points from calling NAV-BEGINNING and NAV-END."
  (save-excursion
    (let ((beginning (funcall nav-beginning))
          (end (funcall nav-end)))
      (slime-eval-region beginning end))))

(defun slime-eval-python-block-at-point ()
  "Evaluate the python block the point is in."
  (interactive)
  (slime-py--eval-nav 'python-nav-beginning-of-block 'python-nav-end-of-block))

(defun slime-eval-python-statement-at-point ()
  "Evaluate the python statement the point is in."
  (interactive)
  (slime-py--eval-nav 'python-nav-beginning-of-statement 'python-nav-end-of-statement))

(defun slime-py--beginning-of-decorators ()
  "Navigate to the start of a group of decorators."
  (unless (bobp)
    (forward-line -1)
    (while (eq ?@ (char-after))
      (forward-line -1))
    (forward-line)))

(defun slime-py--eval-defun ()
  "Eval the current function, including decorators at the start."
  (save-excursion
    (end-of-defun)
    (let ((end (point)))
      (beginning-of-defun)
      (slime-py--beginning-of-decorators)
      (slime-eval-region (point) end))))

(advice-add 'slime-eval-defun :override 'slime-py--eval-defun)

(defun slime-py-eval-region-in-frame (start end)
  "Eval the region from START to END in the selected debugger stack frame."
  (interactive "r")
  (unless (numberp slime-current-thread)
    (user-error "Run this command after selecting a frame from a backtrace,using `sldb-show-source' (bound to ?v by default)"))
  (let ((package (slime-current-package))
        (expr (buffer-substring-no-properties start end))
        (frame sldb-source-eval-frame-number))
    (slime-eval-async `(swank:eval-string-in-frame ,expr ,frame ,(upcase package))
      (if current-prefix-arg
          'slime-write-string
        'slime-display-eval-result))))

(defun slime-py-eval-class ()
  "Eval the current class, including decorators at the start."
  (interactive)
  (save-excursion
    ;; when python-nav-backward-up-list no longer moves point,
    ;; then we should be at top level class definition
    (beginning-of-line) ; python-nav-backward-up-list gets stuck inside quotes
    (cl-do ((prev nil pos)
            (pos (point) (point)))
        ((eql prev pos))
      (python-nav-backward-up-list))

    (if (looking-at "class ")
        (progn
          (slime-py--beginning-of-decorators)
          (let ((start (point)))
            (end-of-defun)
            (slime-eval-region start (point))))
      (message "Not in class statement"))))

(defvar-local slime-repl-original-package nil)

(defun sldb-set-repl-to-frame ()
  "Set the repl to the stack frame at point."
  (interactive)
  (unless slime-repl-original-package
    (setq slime-repl-original-package (slime-lisp-package)))
  (let* ((frame (sldb-frame-number-at-point))
         (pkg (slime-eval `(swank:frame-package-name ,frame))))
    (slime-repl-set-package (format "%s [frame %d in thread %d]"
                                    pkg
                                    frame
                                    slime-current-thread)))
  (slime-switch-to-output-buffer))

(defun sldb-restore-repl-package-on-close (thread _level &optional _stepping)
  "Restore the repl package when the backtrace is closed.
THREAD identifies sldb buffer."
  (with-current-buffer (sldb-find-buffer thread)
      (when slime-repl-original-package
        (slime-repl-set-package slime-repl-original-package))))

(advice-add 'sldb-exit :before 'sldb-restore-repl-package-on-close)

(defun slime-py--show-source-location (oldfun source-location
                                              &optional highlight recenter-arg)
  "Handles highlighting the exact python source snippet.
If :end-position is the last element of SOURCE-LOCATION, then remove it before
calling OLDFUN so as not to confuse slime, and highlight to :end-position."
  (if (eq :end-position (caar (last source-location)))
      (let ((end-position (cadr (last source-location)))
            (position (cadr (assq :position source-location))))
        (setf (car (last source-location)) nil)
        (funcall oldfun source-location nil recenter-arg)
        (when highlight
          (slime-highlight-sexp position end-position)))
    (funcall oldfun source-location highlight recenter-arg)))

(advice-add 'slime-show-source-location :around 'slime-py--show-source-location)

(defclass slime-py--filter-option (transient-switch)
  ((format :initform " %k %d")
   (argument :initform ""))
  "Class for boolean inspector options.")

(defun slime-py--set-filter-options ()
  "Set filter options and refresh inspector."
  (slime-eval-async `(inspector:set-filter-options ',(transient-args 'slime-inspector-transient))
    (let ((point (slime-inspector-position)))
      (lambda (parts)
        (slime-open-inspector parts point)))))

(cl-defmethod transient-init-value :before ((obj slime-py--filter-option))
  "Set argument to key in OBJ on init."
  (oset obj argument (oref obj key)))

(cl-defmethod transient-infix-set :after ((_obj slime-py--filter-option) _value)
  "Set filter options on change."
  (slime-py--set-filter-options))

(cl-defmethod transient-format-description ((obj slime-py--filter-option))
  "Bold the description for enabled options in OBJ."
  (propertize (transient--get-description obj) 'face
              (if (oref obj value)
                  'transient-value
                'transient-inactive-value)))

(transient-define-infix slime-inspector-toggle ()
  "Toggle display of the given attribute type."
  :transient 'transient--do-call
  :class slime-py--filter-option)

(defun slime-inspector-filter ()
  "Show filter transient menu, set initial options, and refresh the inspector."
  (interactive)
  (slime-inspector-transient)
  (slime-py--set-filter-options))

(transient-define-suffix slime-py--reset-inspector-transient ()
  "Clear all filter options and refresh inspector."
  :transient 'transient--do-call
  (interactive)
  (transient-reset)
  (slime-py--set-filter-options))

(transient-define-prefix slime-inspector-transient ()
  "Open transient menu to hide or show different types of attributes in the inspector."
  [("p" "private (starts with _)" slime-inspector-toggle)
   ("d" "dunder (starts with __)" slime-inspector-toggle)
   ("D" "doc strings" slime-inspector-toggle)
   ("m" "user-defined methods" slime-inspector-toggle)
   ("b" "built-in methods" slime-inspector-toggle)
   ("w" "method-wrapper methods" slime-inspector-toggle)
   ("a" "show all" slime-inspector-toggle)
   ("r" "reset" slime-py--reset-inspector-transient)
   ("v" "toggle verbose" slime-inspector-toggle-verbose :transient transient--do-call)
   ("q" "quit" transient-save-and-exit)])

(defun slime-inspect-last-result ()
  "Inspect the last evaluation result."
  (interactive)
  (slime-inspect "_"))

(add-to-list 'slime-lisp-implementations '(python ("python3" "-i")))
(add-to-list 'slime-lisp-implementations '(uv-python ("uv" "run" "python" "-i")))

(defun slime-py-init-command (port-filename _coding-system)
  "Return a string to load swanky_python and save port to PORT-FILENAME."
  (format "import swanky_python, pathlib
thread, port = swanky_python.start()
pathlib.Path('%s').write_text(str(port))
thread.join()
"
          port-filename))

(advice-add 'slime-init-command :override 'slime-py-init-command)

(defun slime-py-toggle-threads-tasks ()
  "Switch the slime-list-threads view between threads and async tasks."
  (interactive)
  (slime-eval-async '(swank:toggle-list-threads-tasks)
    (lambda (_) (slime-update-threads-buffer))))

(advice-add 'slime-qualify-cl-symbol-name :override #'identity)

(setopt slime-help-parse-docstrings nil
        slime-company-after-completion nil
        slime-operator-before-point-function 'slime-sexp-at-point
        slime-star-display-eval-result-in-buffer t
        slime-autodoc--relevant-hooks '(python-mode-hook slime-repl-mode-hook))

(defun slime-py-find-buffer-package ()
  "Return the python module for current buffer."
  (if (derived-mode-p 'python-mode)
      ;; On the python side it will translate filename to module name.
      (slime-to-lisp-filename (buffer-file-name))
    (slime-lisp-package)))

(advice-add 'slime-repl-init :after
            (lambda (&rest _args)
              (setq slime-find-buffer-package-function 'slime-py-find-buffer-package)))
(add-hook 'slime-repl-mode-hook (lambda () (set-syntax-table python-mode-syntax-table)))

(defun slime-py--repl-set-package (_package)
  "Get python modulename for current filename, to use as default choice."
  (interactive (list (let* ((p (slime-eval `(swank::guess-package ,(slime-current-package))))
                            (p (and (not (equal p (slime-lisp-package))) p)))
                       (slime-read-package-name "Package: " p)))))
(advice-add 'slime-repl-set-package :before 'slime-py--repl-set-package)
(set-keymap-parent slime-repl-mode-map python-mode-map)

(defun slime-py--arglist ()
  "Return text inside parenthesis or nil not inside."
  (save-restriction
    (save-excursion
      (narrow-to-region (python-nav-beginning-of-statement)
                        (python-nav-end-of-statement)))
    (let ((syntax-ppss-table lisp-mode-syntax-table))
      (when-let (open-paren (cadr (syntax-ppss)))
        (save-excursion
          (goto-char open-paren)
          (forward-sexp)
          (buffer-substring-no-properties open-paren (point)))))))
(advice-add 'slime-autodoc--parse-context :override 'slime-py--arglist)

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
(advice-add 'slime-autodoc--fontify :override 'slime-py--fontify)

(defun slime-py--doc-helper (name)
  "Helper function to return nil when NAME not found.
To work with company and doom's +lookup/documentation."
  (let ((orig-buffer (current-buffer)))
    (slime-help-symbol name)
    ;; currently bug in slime-doc where it only does pop-to-buffer after the
    ;; buffer already exists
    (slime-help-symbol name)
    (when (not (eq orig-buffer (current-buffer)))
      (current-buffer))))

(defun slime-trace-dialog-untrace-all ()
  "Untrace everything."
  (interactive)
  (slime-eval '(swank-trace-dialog:dialog-untrace-all)))

(when (require 'slime-company nil t)
  (slime-company-init)
  (add-to-list 'slime-company-major-modes 'python-mode)
  (add-to-list 'company-backends 'company-slime)
  ;; for doom emacs
  (when (boundp '+company-backend-alist)
    (add-to-list '+company-backend-alist '(python-mode company-slime)))
  (advice-add 'slime-company--fontify-lisp :override 'slime-py--fontify)
  (advice-add 'slime-company--doc-buffer
              :override
              (lambda (name)
                (save-window-excursion
                  (slime-py--doc-helper
                   (slime-eval `(completions:full-name-of-candidate ,name)))))))

(when (require 'consult nil t)
  (add-to-list 'consult-mode-histories '(slime-repl-mode slime-repl-input-history
                                         slime-repl-input-history-index comint-bol)))

(setq slime-words-of-encouragement
      (append slime-words-of-encouragement
              '("Beautiful is better than ugly."
                "Explicit is better than implicit."
                "Simple is better than complex."
                "Complex is better than complicated."
                "Flat is better than nested."
                "Sparse is better than dense."
                "Readability counts."
                "Special cases aren't special enough to break the rules."
                "Practicality beats purity."
                "Errors should never pass silently — unless explicitly silenced."
                "In the face of ambiguity, refuse the temptation to guess."
                "There should be one-- and preferably only one --obvious way to do it."
                "Now is better than never."
                "Never is often better than *right* now."
                "If the implementation is hard to explain, it's a bad idea."
                "If the implementation is easy to explain, it may be a good idea."
                "Namespaces are one honking great idea -- let's do more of those!")))

(defun slime-py-open-paren (n)
  "Insert N open parenthesis and show autodoc."
  (interactive "p")
  (slime-echo-arglist)
  (self-insert-command n))
(keymap-unset slime-autodoc-mode-map "SPC")
(keymap-unset slime-editing-map "SPC")
(keymap-unset slime-repl-mode-map "SPC")
(keymap-set slime-editing-map "(" 'slime-py-open-paren)

(add-hook 'python-mode-hook 'slime-editing-mode)

(defslimefun slime-py-rpc-position-contents-filename ()
             "Return the current position, buffer contents, and filename.  In a
repl, filename is nil,  buffer is the current input, and position is relative to
the start of the current prompt."
             (with-current-buffer (window-buffer (selected-window))
               (when (derived-mode-p '(python-mode slime-repl-mode))
                 (save-restriction
                   (widen)
                   (if-let (filename (buffer-file-name))
                       (list (- (point) (point-min))
                             (buffer-substring-no-properties (point-min) (point-max))
                             (slime-to-lisp-filename filename))
                     (save-excursion
                       (let* ((start (comint-line-beginning-position))
                              (point (- (point) start))
                              (point (max point 0)))
                         (comint-next-prompt 1)
                         (list point
                               (buffer-substring-no-properties start (point))
                               nil))))))))

(defun slime-py-describe-presentation (presentation)
  "Open slime-help for the type of PRESENTATION."
  (slime-help-symbol (slime-eval `(swank-common:type-name
                                   (cl:nth-value 0
                                                 (swank:lookup-presented-object
                                                  ',(slime-presentation-id presentation)))))))
(advice-add 'slime-describe-presentation :override 'slime-py-describe-presentation)

(defun slime-py-inspector-describe ()
  "Open slime-help for the type of the currently inspected object."
  (interactive)
  (slime-help-symbol (slime-eval `(inspector:inspectee-type))))
(advice-add 'slime-inspector-describe :override 'slime-py-inspector-describe)

(defun slime-py-generate-slime-secret ()
  "Generate a random ~/.slime-secret file if it doesn't already exist."
  (with-temp-buffer
    (unless (file-exists-p "~/.slime-secret")
      (let ((chars "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789"))
        (dotimes (_ 32)
          (insert (string (aref chars (random (length chars)))))))
      (set-visited-file-name "~/.slime-secret")
      (with-file-modes #o600
        (save-buffer)))))
(slime-py-generate-slime-secret)

(defun slime-py--read-import-candidates (name allp)
  "Complete from a list of candidates that NAME can be imported from.
If ALLP return all possible candidates."
  (let* ((candidates (slime-eval
                      `(autoimport:get-candidates
                        ,name ',allp))))
    (unless candidates
      (error "No candidates found"))
    (if (= 1 (length candidates))
        (caar candidates)
      (let* ((candidate-size (seq-max (mapcar (lambda (candidate) (length (car candidate)))
                                              candidates)))
             (completion-extra-properties
              `(:annotation-function
                ,(lambda (candidate)
                   (concat (make-string (+ 5 (- candidate-size
                                             (length candidate)))
                                      ?\s)
                           (cadr (assoc candidate candidates #'string=)))))))
        (completing-read (concat "Modules with " name ": ")
                         candidates nil t)))))

(defun slime-py-import-symbol-at-point (prefix)
  "Prompt with candidates and import symbol at point or region if selected.
If PREFIX is set, presents all candidates, otherwise filters out unlikely ones."
  (interactive "P")
  (let* ((name (string-remove-prefix "@"
                                     (if (use-region-p)
                                         (string-trim (buffer-substring-no-properties
                                                       (region-beginning)
                                                       (region-end)))
                                       (slime-sexp-at-point))))
         (statement (cond
                     ((slime-eval `(cl:packagep ,name))
                      (concat "import " name))
                     ((slime-eval `(autoimport:get-relative ,name)))
                     (t (format "from %s import %s"
                                (slime-py--read-import-candidates name prefix)
                                name)))))
    (save-restriction
      (widen)
      (save-excursion
        (unless (derived-mode-p 'slime-repl-mode)
          (goto-char (point-min))
          (insert statement ?\n)
          (py-isort-buffer))
        (slime-eval-async `(swank:interactive-eval ,statement))
        (message "added: %s" statement)))))

(defun slime-py-whos ()
  "Show the current global variables."
  (interactive)
  (slime-inspect "globals()"))

(define-slime-contrib slime-py
  "SLIME support for python"
  (:authors "Scott Zimmermann <sczi@disroot.org>")
  (:license "GPL")
  (:slime-dependencies slime-help slime-presentations sldb-source-eval slime-autodoc))

(provide 'slime-py)
;;; slime-py.el ends here
