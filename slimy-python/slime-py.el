;;; slime-py.el --- SLIME support for python -*- lexical-binding: t; -*-

;; Package-Version: 0.0.1
;; Package-Requires: ((emacs "30.1") (py-isort "0.8") (slime "2.32"))
;; URL: https://codeberg.org/sczi/swanky-python/

;;; Commentary:

;; This implements the slime/elisp side of swanky python.

;;; Code:

(require 'py-isort)
(require 'python)
(require 'sldb-source-eval)
(require 'slime)
(require 'slime-autodoc)
(require 'slime-help)
(require 'slime-presentations)
(require 'transient)

(defun slime-py-eval-sexp-at-point ()
  "Eval the sexp the point is in."
  (interactive)
  (slime-interactive-eval (slime-sexp-at-point)))

(defun slime-py-highlight-sexp-at-point ()
  "Highlight the sexp at point."
  (cl-destructuring-bind (start . end)
      (slime-bounds-of-sexp-at-point)
    (slime-flash-region start end)))

(advice-add 'slime-py-eval-sexp-at-point :before 'slime-py-highlight-sexp-at-point)

(advice-add 'slime-eval-region :before 'slime-flash-region)

(defun slime-py--ensure-python-mode ()
  "Switch to python mode if we're not already in it or the slime repl."
  (unless (derived-mode-p '(python-mode slime-repl-mode))
    (python-mode)))

;; switch back from lisp-mode to python-mode for slime buffers
(advice-add 'slime-lisp-mode-hook :after 'slime-py--ensure-python-mode)

(defun slime-py--eval-nav (nav-beginning nav-end)
  "Evaluate the region between the points from calling NAV-BEGINNING and NAV-END."
  (save-excursion
    (let ((beginning (funcall nav-beginning))
          (end (funcall nav-end)))
      (slime-eval-region beginning end))))

(defun slime-py-eval-block-at-point ()
  "Evaluate the python block the point is in."
  (interactive)
  (slime-py--eval-nav 'python-nav-beginning-of-block 'python-nav-end-of-block))

(defun slime-py-eval-statement-at-point ()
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

(defvar-local slime-py-repl-original-package nil)

(defun slime-py-set-repl-to-frame ()
  "Set the repl to the stack frame at point."
  (interactive)
  (unless slime-py-repl-original-package
    (setq slime-py-repl-original-package (slime-lisp-package)))
  (let* ((frame (sldb-frame-number-at-point))
         (pkg (slime-eval `(swank:frame-package-name ,frame))))
    (slime-repl-set-package (format "%s [frame %d in thread %d]"
                                    pkg
                                    frame
                                    slime-current-thread)))
  (slime-switch-to-output-buffer))

(defun slime-py--sldb-restore-repl-package-on-close (thread _level &optional _stepping)
  "Restore the repl package when the backtrace is closed.
THREAD identifies sldb buffer."
  (with-current-buffer (sldb-find-buffer thread)
      (when slime-py-repl-original-package
        (slime-repl-set-package slime-py-repl-original-package))))

(advice-add 'sldb-exit :before 'slime-py--sldb-restore-repl-package-on-close)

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
  (slime-eval-async `(inspector:set-filter-options ',(transient-args 'slime-py-inspector-transient))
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

(transient-define-infix slime-py-inspector-toggle ()
  "Toggle display of the given attribute type."
  :transient 'transient--do-call
  :class slime-py--filter-option)

(defun slime-py-inspector-filter ()
  "Show filter transient menu, set initial options, and refresh the inspector."
  (interactive)
  (slime-py-inspector-transient)
  (slime-py--set-filter-options))

(transient-define-suffix slime-py--reset-inspector-transient ()
  "Clear all filter options and refresh inspector."
  :transient 'transient--do-call
  (interactive)
  (transient-reset)
  (slime-py--set-filter-options))

(transient-define-prefix slime-py-inspector-transient ()
  "Open transient menu to hide or show different types of attributes in the inspector."
  [("p" "private (starts with _)" slime-py-inspector-toggle)
   ("d" "dunder (starts with __)" slime-py-inspector-toggle)
   ("D" "doc strings" slime-py-inspector-toggle)
   ("m" "user-defined methods" slime-py-inspector-toggle)
   ("b" "built-in methods" slime-py-inspector-toggle)
   ("w" "method-wrapper methods" slime-py-inspector-toggle)
   ("a" "show all" slime-py-inspector-toggle)
   ("r" "reset" slime-py--reset-inspector-transient)
   ("v" "toggle verbose" slime-inspector-toggle-verbose :transient transient--do-call)
   ("q" "quit" transient-save-and-exit)])

(defun slime-py-inspect-last-result ()
  "Inspect the last evaluation result."
  (interactive)
  (slime-inspect "_"))

(defun slime-py-kill-last-result ()
  "Copy repr of last result to kill ring."
  (interactive)
  (slime-eval-save "_"))

(add-to-list 'slime-lisp-implementations '(python ("python3")))
(add-to-list 'slime-lisp-implementations '(uv-python ("uv" "run" "python")))

(defun slime-py-init-command (port-filename _coding-system)
  "Return a string to load swanky_python and save port to PORT-FILENAME."
  (format "import swanky_python, pathlib
__swank_thread__, __swank_port__ = swanky_python.start()
pathlib.Path('%s').write_text(str(__swank_port__))
__swank_thread__.join()
"
          port-filename))

(advice-add 'slime-init-command :override 'slime-py-init-command)

(defun slime-py--send-eof-after-init (process &rest _)
  "Send EOF to PROCESS after the init command has been written."
  (process-send-eof process))

(advice-add 'slime-start-swank-server :after #'slime-py--send-eof-after-init)

(defun slime-py--start-lisp-no-tty (orig &rest args)
  "Force a pipe (not a pty) when starting the swanky_python inferior.
Calls ORIG with ARGS and `process-connection-type' nil."
  (let ((process-connection-type nil))
    (apply orig args)))

(advice-add 'slime-start-lisp :around #'slime-py--start-lisp-no-tty)

(defconst slime-py--dir (file-name-directory load-file-name))

(defun slime-py--install-opencode--plugin ()
  "Install opencode plugin needed for Swanky Python MCP to work."
  (when (slime-eval '(server:mcp-server-available-p))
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

(defun slime-py-toggle-threads-tasks ()
  "Switch the slime-list-threads view between threads and async tasks."
  (interactive)
  (slime-eval-async '(swank:toggle-list-threads-tasks)
    (lambda (_) (slime-update-threads-buffer))))

(advice-add 'slime-qualify-cl-symbol-name :override #'identity)

(defun slime-py--run-fun-restricted-to-repl-input (fun)
  "Return a function that will narrow to the current repl input and then run FUN."
  (lambda ()
    (interactive)
    (save-restriction
      (when (derived-mode-p 'slime-repl-mode)
        (narrow-to-region slime-repl-input-start-mark (point)))
      (if (interactive-form fun)
          (call-interactively fun)
        (funcall fun)))))

(setopt slime-help-parse-docstrings nil
        slime-company-after-completion nil
        slime-operator-before-point-function (slime-py--run-fun-restricted-to-repl-input #'python-info-current-symbol)
        slime-star-display-eval-result-in-buffer t
        slime-help-package-format "This is a Python module with %d identifiers."
        slime-help-system-format "This is a Python package distribution with %d dependencies."
        slime-help-systems-buffer-name "*slime-help: registered Python package distributions*"
        slime-help-packages-buffer-name "*slime-help: Python modules*"
        slime-help-print-case 'identity
        slime-help-verbose t
        slime-autodoc--relevant-hooks '(python-mode-hook slime-repl-mode-hook)
        slime-repl-banner-function 'slime-py-repl-banner)

(defun slime-py-find-buffer-package ()
  "Return the python module for current buffer."
  (if-let* ((filename (buffer-file-name)))
      ;; On the python side it will translate filename to module name.
      (slime-to-lisp-filename filename)
    (slime-lisp-package)))

(advice-add 'slime-repl-init :after
            (lambda (&rest _args)
              (setq slime-find-buffer-package-function 'slime-py-find-buffer-package)))

(defun slime-py--propertize-repl-output-string (string)
  "Propertize output STRING so comint fontify input works."
  (propertize string 'field 'output))

(defun slime-py--repl-emit-around (orig string &rest args)
  "Call ORIG with STRING propertized as comint output, and ARGS."
  (apply orig (slime-py--propertize-repl-output-string string) args))

(advice-add 'slime-repl-emit :around #'slime-py--repl-emit-around)
(advice-add 'slime-repl-emit-result :around #'slime-py--repl-emit-around)

(defun slime-py--lisp-mode-variables (oldfun &rest r)
  "Call OLDFUN with R when we're not in slime-repl-mode."
  (if (derived-mode-p 'slime-repl-mode)
      (progn
        (set-syntax-table python-mode-syntax-table)
        (hl-line-mode -1)
        (add-hook 'post-command-hook 'slime-py--multiline-dots nil t)
        (setq-local comment-start "# "
                    comment-start-skip "#+\\s-*"
                    indent-line-function 'slime-py--repl-indent-line
                    indent-tabs-mode nil
                    ;; don't fontify buffer outside of REPL inputs
                    font-lock-fontify-region-function #'ignore
                    font-lock-unfontify-region-function #'ignore
                    comint-indirect-setup-function (lambda ()
                                                     (let ((python-mode-hook nil))
                                                       (python-mode))))
        (comint-fontify-input-mode 1)
        ;; need to initialize indirect buffer before output
        ;; otherwise font lock of the indirect buffer can remove colors from
        ;; python logo
        (comint-indirect-buffer)
        (jit-lock-register #'font-lock-fontify-region t))
    (apply oldfun r)))
(advice-add 'lisp-mode-variables :around 'slime-py--lisp-mode-variables)

(defun slime-py--input-complete-p (start end)
  "Return t if the region from START to END is a completed repl input."
  (if (> (count-lines start end) 1)
      (or (char-equal ?\n (char-before end))
          (char-equal ?\s (char-before end)))
    (not (char-equal ?: (char-before end)))))
(advice-add 'slime-input-complete-p :override 'slime-py--input-complete-p)

(defun slime-py--repl-newline-and-indent ()
  "Insert a newline, then indent the next line."
  (insert "\n")
  (slime-py--repl-indent-line))
(advice-add 'slime-repl-newline-and-indent :override 'slime-py--repl-newline-and-indent)

(defun slime-py--repl-indent-line ()
  "Indent current repl input line."
  (funcall (slime-py--run-fun-restricted-to-repl-input #'python-indent-line)))

(defcustom slime-py-repl-multiline-string "··· "
  "Used to show the start of line in multiline repl inputs."
  :type 'string
  :group 'slime-py)

(custom-set-faces
  '(slime-repl-input-face ((t ()))))

(defun slime-py--multiline-dots ()
  "Redraw dots to show indentation for multiline repl inputs."
  (with-silent-modifications
    (save-excursion
      (goto-char slime-repl-input-start-mark)
      (remove-overlays (point) (point-max) 'before-string slime-py-repl-multiline-string)
      (forward-line)
      (while (not (eobp))
        (overlay-put (make-overlay (point) (point)) 'before-string slime-py-repl-multiline-string)
        (forward-line)))))

(defun slime-py--repl-set-package (_package)
  "Get python modulename for current filename, to use as default choice."
  (interactive (list (let* ((p (slime-eval `(swank::guess-package ,(slime-current-package))))
                            (p (and (not (equal p (slime-lisp-package))) p)))
                       (slime-read-package-name "Package: " p)))))
(advice-add 'slime-repl-set-package :before 'slime-py--repl-set-package)
(set-keymap-parent slime-repl-mode-map python-mode-map)
(keymap-set slime-repl-mode-map "DEL" (slime-py--run-fun-restricted-to-repl-input
                                       #'python-indent-dedent-line-backspace))
(keymap-set slime-repl-mode-map "<backtab>" (slime-py--run-fun-restricted-to-repl-input
                                             #'python-indent-dedent-line))
(derived-mode-set-parent 'slime-repl-mode 'python-mode)

(defun slime-py--arglist ()
  "Return text inside parenthesis or nil not inside."
  (save-restriction
    (save-excursion
      (python-nav-beginning-of-statement)
      (when (and slime-repl-input-start-mark
                 (< (point) slime-repl-input-start-mark))
        (goto-char slime-repl-input-start-mark))
      (narrow-to-region (point)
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

(defun slime-py-trace-dialog-untrace-all ()
  "Untrace everything."
  (interactive)
  (slime-eval '(swank-trace-dialog:dialog-untrace-all)))

(when (require 'slime-company nil t)
  ;; avoid byte compiler warnings
  (declare-function slime-company-init "slime-company")
  (defvar slime-company-major-modes)
  (defvar company-backends)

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
                  (slime-help-symbol
                   (slime-eval `(completions:full-name-of-candidate ,name)))))))

(when (require 'consult nil t)
  ;; avoid byte compiler warnings
  (defvar consult-mode-histories)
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
(add-hook 'python-mode-hook 'slime-lisp-mode-hook)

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

(defslimefun slime-py--import (name prefix)
  "Prompt with candidates for name, import it, and insert import statement into
the buffer."
  (let ((statement (cond
                    ((slime-eval `(cl:packagep ,name))
                     (concat "import " name))
                    ((slime-eval `(autoimport:get-relative ,name)))
                    (t (format "from %s import %s"
                               (slime-py--read-import-candidates name prefix)
                               name)))))
    (with-current-buffer (window-buffer (selected-window))
      (save-restriction
        (widen)
        (save-excursion
          (unless (or (derived-mode-p 'slime-repl-mode)
                      (string-equal (buffer-name) "*slime-scratch*"))
            (goto-char (point-min))
            (insert statement ?\n)
            (py-isort-buffer))
          (slime-eval `(swank:interactive-eval ,statement))
          (message "added: %s" statement))))))

(defslimefun slime-py--inspector-reinspect (parts)
  "Reinspect PARTS from python."
  (let ((point (slime-inspector-position)))
    (save-window-excursion
      (slime-open-inspector parts point))))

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
  (slime-py--import
   (string-remove-prefix
    "@"
    (if (use-region-p)
        (string-trim (buffer-substring-no-properties
                      (region-beginning)
                      (region-end)))
      (slime-sexp-at-point)))
   prefix))

(defun slime-py-whos ()
  "Show the current global variables."
  (interactive)
  (slime-inspect "\"inspect-globals-0cad24d1-26f7-4959-9552-1d56a0f875f5\""))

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

(defun slime-py-add-to-pythonpath ()
  "Add the current buffer's directory to python's sys.path."
  (interactive)
  (with-temp-buffer
    (slime-eval `(swank:add-path ,default-directory))
    (message "added: %s" default-directory)))

(defun slime-py-load-pydumpling (filename)
  "Load pydumpling from FILENAME into slime debugger."
  (interactive "fPydumpling file: ")
  (slime-eval-async `(debugger:load-pydumpling ,filename)))

(defun slime-py--extract (new-name refactor)
  "Extract using REFACTOR into NEW-NAME."
  (slime-eval-async `(,refactor ,new-name
                      ,@(when (use-region-p)
                          (list (region-beginning) (region-end))))
    (lambda (_) (revert-buffer t t))))

(defun slime-py-extract-variable (new-name)
  "Extract the expression around point or region to variable named NEW-NAME."
  (interactive "sNew name: ")
  (slime-py--extract new-name 'refactor:extract-variable))

(defun slime-py-extract-function (new-name)
  "Extract the expression around point or region to function named NEW-NAME."
  (interactive "sNew name: ")
  (slime-py--extract new-name 'refactor:extract-function))

(defun slime-py-refactor-inline ()
  "Inline variable at point."
  (interactive)
  (slime-eval-async '(refactor:inline)
    (lambda (_) (revert-buffer t t))))

(defun slime-py-refactor-rename (new-name)
  "Rename variable at point to NEW-NAME."
  (interactive "sNew name: ")
  (when (use-region-p)
    (error "Doesn't take region"))
  (slime-py--extract new-name 'refactor:rename))

(defun slime-py-edit-definition ()
  "Lookup the definition of the name at point."
  (interactive)
  (slime-eval-async `(swank:find-definition)
    (lambda (location)
      (if location
          (progn
            (slime-push-definition-stack)
            (slime-pop-to-location location))
        (message "Definition not found.")))))

(advice-add 'slime-edit-definition :override 'slime-py-edit-definition)

(defun slime-py-company--fetch-candidates-simple (prefix)
  "Fetch completion candidates for PREFIX."
  (cons :async
        (lambda (callback)
          (slime-eval-async `(swank:simple-completions ,prefix ,(slime-current-package))
            (lambda (result)
              (funcall callback
                       (mapcar
                        (lambda (completion)
                          (cl-destructuring-bind (sym flags)
                              completion
                            (propertize sym 'flags flags)))
                        result)))))))

(advice-add 'slime-company--fetch-candidates-simple :override 'slime-py-company--fetch-candidates-simple)

(defun slime-py-call-defun ()
  "Insert a call to the function defined around point into the REPL."
  (interactive)
  (let* ((module (slime-eval `(swank::guess-package ,(slime-current-package))))
         (repl-module (slime-lisp-package))
         (function-with-dot (python-info-current-defun))
         (function (substring function-with-dot 0 (cl-position ?. function-with-dot))))
    (slime-switch-to-output-buffer)
    (when (not (equal module repl-module))
      (slime-eval `(swank-repl:listener-eval ,(concat "import " module)))
      (setf function (concat module "." function)))
    (goto-char slime-repl-input-start-mark)
    (insert function "()")
    (backward-char 2)
    (slime-echo-arglist)
    (forward-char)))

(advice-add 'slime-call-defun :override 'slime-py-call-defun)

(define-slime-contrib slime-py
  "SLIME support for python"
  (:authors "Scott Zimmermann <sczi@disroot.org>")
  (:license "GPL")
  (:slime-dependencies slime-help slime-presentations sldb-source-eval slime-autodoc))

(provide 'slime-py)
;;; slime-py.el ends here
