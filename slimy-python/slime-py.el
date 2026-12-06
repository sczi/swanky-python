;;; slime-py.el --- SLIME support for python -*- lexical-binding: t; -*-

;; Package-Version: 0.0.1
;; Package-Requires: ((emacs "31.1") (py-isort "0.8") (slime "2.32"))
;; URL: https://github.com/sczi/swanky-python/

;;; Commentary:

;; This implements the slime/elisp side of swanky python.

;;; Code:

(require 'py-isort)
(require 'python)
(require 'sldb-source-eval)
(require 'slime)
(require 'slime-autodoc)
(require 'slime-breakpoints)
(require 'slime-fuzzy)
(require 'slime-help)
(require 'slime-presentations)
(require 'slime-py-common)
(require 'transient)
(require 'treesit)

(with-eval-after-load 'opencode
  (require 'slime-py-ai))

(with-eval-after-load 'ob-python
  (require 'slime-py-org))

(add-to-list 'major-mode-remap-defaults '(python-mode . python-ts-mode))

(defun slime-py--dotted-name (node)
  "Return the dotted path up to and including the identifier NODE."
  (let (parent)
    (while (and (setq parent (treesit-node-parent node))
                (equal "attribute" (treesit-node-type parent))
                (treesit-node-eq node (treesit-node-child-by-field-name
                                       parent "attribute")))
      (setq node parent))
    node))

(defun slime-py--sexp-node ()
  "Return the expression node at point.
On a name, that is the dotted path up to and including it, otherwise the
node enclosing the token at point, such as a call or subscript.
Tokens of a call's argument list, like its parens, select the whole call."
  (let ((node (treesit-node-at (point))))
    (if (not (equal "identifier" (treesit-node-type node)))
        (let ((parent (treesit-node-parent node)))
          (if (equal "argument_list" (treesit-node-type parent))
              (treesit-node-parent parent)
            parent))
      (slime-py--dotted-name node))))

(defun slime-py--evil-on-closer-p ()
  "Return the closing token under the cursor in evil normal or visual state."
  (and (bound-and-true-p evil-local-mode)
       (memq (bound-and-true-p evil-state) '(normal visual))
       (let ((node (treesit-node-at (point))))
         (and (= (treesit-node-start node) (point))
              (member (treesit-node-type node) '(")" "]" "}" "string_end"))
              node))))

(defun slime-py--tokens-at-point ()
  "Return the leaf nodes touching point: the one at point, then the one before.
In evil normal or visual state with the cursor on a closing bracket or
quote, return just that token, so it selects the expression it closes."
  (let ((closer (slime-py--evil-on-closer-p)))
    (if closer
        (list closer)
      (seq-filter (lambda (node)
                    (and node (<= (treesit-node-start node) (point) (treesit-node-end node))))
                  (list (treesit-node-at (point))
                        (treesit-node-at (max (point-min) (1- (point)))))))))

(defun slime-py--identifier-at-point ()
  "Return the identifier node at or just before point, or nil."
  (seq-find (lambda (node) (equal "identifier" (treesit-node-type node)))
            (slime-py--tokens-at-point)))

(defun slime-py--symbol-node ()
  "Return the dotted name node at or just before point, or nil.
If the path contains anything but names, like a call or subscript,
return just the identifier."
  (let ((id (slime-py--identifier-at-point)))
    (when id
      (let ((name (slime-py--dotted-name id)))
        (if (string-match-p (rx bos (+ (or word (syntax symbol) ".")) eos)
                            (treesit-node-text name t))
            name
          id)))))

(defun slime-py--expression-node ()
  "Return the smallest expression node at or just before point, or nil.
On a name, that is the dotted path up to and including it.  Punctuation
and string parts select the enclosing node.  Statements are never returned."
  (let* ((id (slime-py--identifier-at-point))
         (node (if id
                   (slime-py--dotted-name id)
                 (car (slime-py--tokens-at-point)))))
    (while (and node (or (not (treesit-node-check node 'named))
                         (member (treesit-node-type node)
                                 '("string_start" "string_content" "string_end"
                                   "escape_sequence" "interpolation" "argument_list"))))
      (setq node (treesit-node-parent node)))
    (and node
         (not (member (slime-py--node-type (treesit-node-parent node)) '("module" "block")))
         (not (string-match-p
               (rx bos (or "module" "block" "comment" "assignment" "augmented_assignment"
                           "keyword_argument" "pair" (seq (+ anychar) (or "_statement" "_clause"
                                                                          "_definition")))
                   eos)
               (treesit-node-type node)))
         node)))

(defun slime-py--node-bounds (node)
  "Return (START . END) of NODE, or nil if NODE is nil."
  (and node (cons (treesit-node-start node) (treesit-node-end node))))

(defun slime-py--repl-update-parser (&rest _)
  "Limit the repl's python parser to the current input."
  (when-let* (((derived-mode-p 'slime-repl-mode))
              (parser (car (treesit-parser-list nil 'python)))
              (start (and slime-repl-input-start-mark
                          (marker-position slime-repl-input-start-mark))))
    (save-restriction
      (widen)
      (treesit-parser-set-included-ranges parser `((,start . ,(point-max)))))))
;; the mark can also move without the text changing
(advice-add 'slime-mark-input-start :after #'slime-py--repl-update-parser)

(defun slime-py--parsed-at-point-p ()
  "Return non-nil if point is in code parsed as python.
In the repl only the current input is, not output or previous inputs."
  (and (treesit-parser-list nil 'python)
       (or (not (derived-mode-p 'slime-repl-mode))
           (>= (point) slime-repl-input-start-mark))))

(defun slime-py--bounds-of-symbol-at-point (oldfun)
  "Return bounds of the dotted name at point, using OLDFUN outside python code."
  (if (slime-py--parsed-at-point-p)
      (slime-py--node-bounds (slime-py--symbol-node))
    (funcall oldfun)))
(advice-add 'slime-bounds-of-symbol-at-point :around #'slime-py--bounds-of-symbol-at-point)

(defun slime-py--bounds-of-sexp-at-point (oldfun)
  "Return bounds of the expression at point, using OLDFUN outside python code."
  (if (slime-py--parsed-at-point-p)
      (slime-py--node-bounds (slime-py--expression-node))
    (funcall oldfun)))
(advice-add 'slime-bounds-of-sexp-at-point :around #'slime-py--bounds-of-sexp-at-point)

(advice-add 'slime-eval-region :override #'slime-py--eval-region)

(defun slime-py-eval-sexp-at-point ()
  "Eval the expression the point is in."
  (interactive)
  (let ((node (or (and (slime-py--parsed-at-point-p) (slime-py--sexp-node))
                  (user-error "No expression at point"))))
    (slime-flash-region (treesit-node-start node) (treesit-node-end node))
    (slime-py--eval-region (treesit-node-start node) (treesit-node-end node))))

(defun slime-py--full-expression (node)
  "Extend NODE to the whole attribute/call/subscript chain it begins."
  (let (parent)
    (while (and (setq parent (treesit-node-parent node))
                (member (treesit-node-type parent) '("attribute" "call" "subscript"))
                (= (treesit-node-start parent) (treesit-node-start node)))
      (setq node parent))
    node))

(defun slime-py-wrap-and-insert (beg end)
  "Wrap the text between BEG and END in parens, leaving point before them.
Interactively, BEG and END span the region if active, or else the full
expression at point.  Ready to type a function name, turning foo(3) into
bar(foo(3))."
  (interactive
   (if (use-region-p)
       (list (region-beginning) (region-end))
     (let ((node (slime-py--full-expression
                  (or (slime-py--expression-node) (user-error "No expression at point")))))
       (list (treesit-node-start node) (treesit-node-end node)))))
  (let ((start (copy-marker beg)))
    (deactivate-mark)
    (save-excursion
      (goto-char end)
      (insert ")")
      (goto-char start)
      (insert "("))
    (goto-char start)
    (set-marker start nil)
    (when (fboundp 'evil-insert-state)
      (evil-insert-state))))

(defun slime-py--list-start ()
  "Return the position just inside the innermost brackets around point.
In evil normal state, a cursor on an opening bracket counts as inside it."
  (let ((pos (if (and (eq (bound-and-true-p evil-state) 'normal)
                      (looking-at-p "\\s("))
                 (1+ (point))
               (point))))
    (1+ (or (nth 1 (save-excursion (syntax-ppss pos)))
            (user-error "Not in an argument list")))))

(defun slime-py--arg-starts (start)
  "Return the positions of the elements in the brackets whose inside is at START."
  (save-excursion
    (let ((end (or (ignore-errors (scan-lists (1- start) 1 0)) (point-max)))
          (starts (list start)))
      (goto-char start)
      (while (search-forward "," end t)
        (let ((state (save-excursion (syntax-ppss))))
          (when (and (eql (nth 1 state) (1- start))
                     (not (nth 8 state))) ; in a string or comment
            (push (point) starts))))
      (cl-loop for pos in (nreverse starts)
               do (goto-char pos)
               (forward-comment (buffer-size)) ; skips whitespace too
               unless (or (eobp) (looking-at-p "\\s)"))
               collect (point)))))

(defun slime-py--arg-separator (arg)
  "Return the whitespace to separate a new element from its neighbour.
That is a newline and indentation if the element at ARG starts its line,
otherwise a space."
  (let ((before (save-excursion
                  (goto-char arg)
                  (buffer-substring-no-properties (pos-bol) arg))))
    (if (string-blank-p before)
        (concat "\n" before)
      " ")))

(defun slime-py--insert-in-list (fun)
  "Call FUN to insert in the list at point, then enter evil insert state.
FUN is passed the position just inside the brackets and those of the
elements.  If there are no elements, just move inside the brackets.
In the repl, only consider the current input."
  (save-restriction
    (when (derived-mode-p 'slime-repl-mode)
      (narrow-to-region slime-repl-input-start-mark (point-max)))
    (let* ((start (slime-py--list-start))
           (args (slime-py--arg-starts start)))
      (if args
          (funcall fun start args)
        (goto-char start))))
  (when (and (bound-and-true-p evil-local-mode)
             (fboundp 'evil-insert-state))
    (evil-insert-state)))

(defun slime-py-insert-first-arg ()
  "Make room for a new first element in the argument list or brackets at point.
It goes on its own line if the existing elements do."
  (interactive "*")
  (slime-py--insert-in-list
   (lambda (_start args)
     (goto-char (car args))
     (save-excursion
       (insert "," (slime-py--arg-separator (or (cadr args) (car args))))))))

(defun slime-py-append-arg ()
  "Make room for a new last element in the argument list or brackets at point.
It goes on its own line if the last element does."
  (interactive "*")
  (slime-py--insert-in-list
   (lambda (start args)
     (let ((separator (slime-py--arg-separator (car (last args)))))
       (goto-char (1- (scan-lists (1- start) 1 0)))
       (forward-comment (- (buffer-size)))
       (unless (eq (char-before) ?,)
         (insert ","))
       (cond ((looking-at-p "[ \t]+\\s)")
              (delete-horizontal-space))
             ((and (string-prefix-p "\n" separator)
                   (looking-at-p "[ \t]*\\(#.*\\)?$"))
              (goto-char (pos-eol))))   ; keep a comment with its element
       (insert separator)))))

(advice-add 'slime-eval-region :before 'slime-flash-region)

(defun slime-py--ensure-python-mode ()
  "Switch to python mode if we're not already in it or the slime repl."
  (unless (derived-mode-p 'python-base-mode)
    (python-ts-mode)))

;; switch back from lisp-mode to python-mode for slime buffers
(advice-add 'slime-lisp-mode-hook :after 'slime-py--ensure-python-mode)

(defun slime-py--eval-node (node what)
  "Evaluate NODE, or signal that point is not in WHAT."
  (unless (and node (slime-py--parsed-at-point-p))
    (user-error "Not in %s" what))
  (let ((region (slime-py--node-region node)))
    (slime-eval-region (car region) (cdr region))))

(defun slime-py-eval-statement-at-point ()
  "Evaluate the python statement the point is in."
  (interactive)
  (slime-py--eval-node (slime-py--statement) "a statement"))

(defun slime-py--outermost (pred)
  "Return the outermost node containing point that satisfies PRED."
  (let ((node (treesit-node-at (point)))
        found)
    (while (setq node (treesit-parent-until node pred t))
      (setq found node
            node (treesit-node-parent node)))
    found))

(defun slime-py--outermost-defun ()
  "Return the outermost function_definition or class_definition containing point."
  (slime-py--outermost
   (lambda (n)
     (member (treesit-node-type n) '("function_definition" "class_definition")))))

(defun slime-py--eval-defun ()
  "Eval the outermost function or class at point, including decorators.
Outside of any definition, eval the top-level statement at point."
  (let ((node (slime-py--outermost-defun)))
    (slime-py--eval-node (if node
                             (slime-py--with-decorators node)
                           (slime-py--top-level-statement))
                         "a statement")))

(advice-add 'slime-eval-defun :override 'slime-py--eval-defun)

(defun slime-py-eval-region-in-frame (start end)
  "Eval the region from START to END in the selected debugger stack frame."
  (interactive "r")
  (unless (numberp slime-current-thread)
    (user-error "Run this command after selecting a frame from a backtrace,using `sldb-show-source' (bound to ?v by default)"))
  (slime-py--eval-region start end sldb-source-eval-frame-number))

(defvar-local slime-py--repl-original-package nil
  "In the repl buffer, the state from before it was set to a frame.
A list (PACKAGE PROMPT PENDING), where PENDING is the position of the last
prompt if its input was still being evaluated, else nil.")

(defun slime-py--repl-prompt-p ()
  "Return non-nil if the repl shows a prompt, rather than awaiting a result."
  (>= slime-repl-prompt-start-mark slime-output-end))

(defun slime-py-set-repl-to-frame ()
  "Set the repl to the stack frame at point."
  (interactive)
  (let* ((frame (sldb-frame-number-at-point))
         (pkg (slime-eval `(swank:frame-package-name ,frame))))
    (unless (string-match-p " \\[frame [0-9]+ in thread [0-9]+\\]\\'" (slime-lisp-package))
      (with-current-buffer (slime-output-buffer)
        (setq slime-py--repl-original-package
              (list (slime-lisp-package)
                    (slime-lisp-package-prompt-string)
                    (unless (slime-py--repl-prompt-p)
                      (marker-position slime-repl-prompt-start-mark))))))
    (slime-repl-set-package (format "%s [frame %d in thread %d]"
                                    pkg
                                    frame
                                    slime-current-thread)))
  (slime-switch-to-output-buffer))

(defun slime-py--sldb-restore-repl-package (thread &rest _)
  "Restore the repl package if it was set to a frame in THREAD.
Replace the frame's prompt, or just remove it if an evaluation is pending, as
SLIME can't insert the outcome of that before a prompt.
Don't wait for a reply from python: when stepping, the next :debug message
could arrive meanwhile, and SLIME would enter a recursive edit."
  (when (string-suffix-p (format " in thread %s]" thread) (slime-lisp-package))
    (with-current-buffer (slime-output-buffer)
      (pcase slime-py--repl-original-package
        (`(,package ,prompt ,pending)
         (setf (slime-lisp-package) package
               (slime-lisp-package-prompt-string) prompt)
         (setq slime-buffer-package package)
         (when (slime-py--repl-prompt-p)
           (save-excursion
             (let ((inhibit-read-only t))
               (delete-region slime-repl-prompt-start-mark slime-repl-input-start-mark))
             (if pending
                 (set-marker slime-repl-prompt-start-mark pending)
               (slime-repl-insert-prompt)))))))))

(advice-add 'sldb-exit :before #'slime-py--sldb-restore-repl-package)

(defun slime-py--sldb-show-paused-frame (thread _level condition &rest _)
  "Show the top frame's locals and source if CONDITION says THREAD is paused.
Like `sldb-show-source', so code can be evaluated in the frame from there."
  (pcase (assq :paused-at-frame (nth 2 condition))
    (`(:paused-at-frame ,frame)
     (with-current-buffer (sldb-find-buffer thread)
       ;; Locals first: fetching them waits, and the source arriving meanwhile
       ;; could take over the sldb window that `sldb-toggle-details' needs.
       (save-excursion
         (goto-char sldb-backtrace-start-marker)
         (sldb-toggle-details t))
       (sldb-source-eval-show-frame-source frame)))))

(advice-add 'sldb-setup :after #'slime-py--sldb-show-paused-frame)

(defun slime-py--sldb-stepping-finished (buffer)
  "Stop evaluating in a frame from source buffers if BUFFER's thread ran on."
  (when (and (buffer-live-p buffer)
             (not (buffer-local-value 'sldb-level buffer)))
    (sldb-source-eval-quit)))

(advice-add 'sldb-close-step-buffer :before #'slime-py--sldb-stepping-finished)

(defun slime-py--char-position (position)
  "Convert POSITION, a byte offset from swank, as SLIME does to go there."
  (save-excursion
    (save-restriction
      (widen)
      (slime-goto-location-position (list :position position))
      (point))))

(defun slime-py--show-source-location (oldfun source-location
                                              &optional highlight recenter-arg)
  "Handles highlighting the exact python source snippet.
If :end-position is the last element of SOURCE-LOCATION, then remove it before
calling OLDFUN so as not to confuse slime, and highlight to :end-position."
  (if (eq :end-position (car-safe (car (last source-location))))
      (let ((end-position (cadar (last source-location)))
            (position (cadr (assq :position source-location))))
        (setf (car (last source-location)) nil)
        (funcall oldfun source-location nil recenter-arg)
        (when highlight
          (slime-highlight-sexp (slime-py--char-position position)
                                (slime-py--char-position end-position))))
    (funcall oldfun source-location highlight recenter-arg)))

(advice-add 'slime-show-source-location :around 'slime-py--show-source-location)

;;; Breakpoints

(defvar slime-py--breakpoints nil
  "The breakpoints python last told us of, as plists.")

(defvar slime-py--breakpoint-overlays nil
  "Overlays marking breakpoints, which move with the text as it's edited.
Their `slime-py-breakpoint' property is the line python has it on.")

(defun slime-py--buffer-breakpoint-overlays ()
  "Return the overlays marking breakpoints in the current buffer."
  (seq-filter (lambda (overlay) (eq (overlay-buffer overlay) (current-buffer)))
              slime-py--breakpoint-overlays))

(defun slime-py--sync-breakpoints ()
  "Tell python the source of this buffer and where its breakpoints moved to."
  (let ((overlays (slime-py--buffer-breakpoint-overlays))
        moves)
    (dolist (overlay overlays)
      (let ((line (line-number-at-pos (overlay-start overlay) t)))
        (push (list (overlay-get overlay 'slime-py-breakpoint) line) moves)
        (overlay-put overlay 'slime-py-breakpoint line)))
    (slime-eval
     `(breakpoints:sync-lines ,(slime-to-lisp-filename (buffer-file-name))
       ',moves
       ,(and (buffer-modified-p)
             (save-restriction
               (widen)
               (buffer-substring-no-properties
                (point-min) (point-max))))))))

(defun slime-py--mark-breakpoint (breakpoint)
  "Mark BREAKPOINT in the current buffer."
  (save-excursion
    (save-restriction
      (widen)
      (goto-char (point-min))
      (forward-line (1- (plist-get breakpoint :line)))
      ;; advance when inserting a line before it
      (let ((overlay (make-overlay (point) (point) nil t t)))
        (overlay-put overlay 'slime-py-breakpoint (plist-get breakpoint :line))
        (overlay-put overlay 'before-string
                     (propertize "x" 'display
                                 `(left-fringe filled-square
                                   ,(if (plist-get breakpoint :enabled)
                                        'error
                                      'shadow))))
        (push overlay slime-py--breakpoint-overlays)))))

(defun slime-py--mark-breakpoints-in-buffer ()
  "Mark the breakpoints in the current buffer, if it's a newly visited file."
  (when (and slime-py--breakpoints buffer-file-name
             (not (slime-py--buffer-breakpoint-overlays)))
    (dolist (breakpoint slime-py--breakpoints)
      (when (eq (current-buffer)
                (find-buffer-visiting
                 (slime-from-lisp-filename (plist-get breakpoint :file))))
        (slime-py--mark-breakpoint breakpoint)))))

(add-hook 'python-base-mode-hook #'slime-py--mark-breakpoints-in-buffer)

(defun slime-py--clear-breakpoint-marks ()
  "Remove the marks of all breakpoints."
  (mapc #'delete-overlay slime-py--breakpoint-overlays)
  (setq slime-py--breakpoint-overlays nil))

(defun slime-py--sync-all-breakpoints ()
  "Sync the breakpoints of all buffers with python."
  (dolist (buffer (delete-dups (delq nil (mapcar #'overlay-buffer
                                                 slime-py--breakpoint-overlays))))
    (with-current-buffer buffer
      (when buffer-file-name
        (slime-py--sync-breakpoints)))))

(defun slime-py--show-breakpoints (breakpoints)
  "Show BREAKPOINTS, all that python has, in their buffers and the list."
  (setq slime-py--breakpoints breakpoints)
  (slime-py--clear-breakpoint-marks)
  (when-let* ((buffer (get-buffer "*slime-breakpoints*")))
    (with-current-buffer buffer
      (let ((inhibit-read-only t))
        (erase-buffer)
        (slime-py--insert-breakpoints))))
  (dolist (breakpoint breakpoints)
    (when-let* ((buffer (find-buffer-visiting
                         (slime-from-lisp-filename (plist-get breakpoint :file)))))
      (with-current-buffer buffer
        (slime-py--mark-breakpoint breakpoint)))))

(defun slime-py--refresh-breakpoints ()
  "Sync breakpoints in edited buffers with python, then show those it has."
  (slime-py--sync-all-breakpoints)
  (slime-py--show-breakpoints
   (slime-eval '(slime-breakpoints:list-of-breakpoints))))

;; All commands of slime-breakpoints end with this
(advice-add 'slime-breakpoints--refresh-breakpoints-buffer
            :override #'slime-py--refresh-breakpoints)

(defun slime-py--breakpoints-connected ()
  "Show the breakpoints of a new connection, forgetting those of the last."
  (slime-py--clear-breakpoint-marks)
  (slime-py--refresh-breakpoints))
(add-hook 'slime-connected-hook #'slime-py--breakpoints-connected)

(defun slime-py--buffer-breakpoints-edited (&rest _)
  "Update breakpoints if the current buffer has any."
  (when (and buffer-file-name
             (slime-connected-p)
             (slime-py--buffer-breakpoint-overlays))
    (slime-py--refresh-breakpoints)))

(advice-add 'slime-py--eval-region :before #'slime-py--buffer-breakpoints-edited)
(add-hook 'after-save-hook #'slime-py--buffer-breakpoints-edited)
(add-hook 'after-revert-hook #'slime-py--buffer-breakpoints-edited)

(defun slime-py--change-breakpoint (form &optional package)
  "Evaluate FORM in PACKAGE, then show the message and breakpoints it returns."
  (slime-py--sync-all-breakpoints)
  (when buffer-file-name
    (slime-py--sync-breakpoints))       ; this buffer may not have any yet
  ;; Don't wait for the reply: if the code is running, it could hit the
  ;; breakpoint meanwhile, and SLIME would enter a recursive edit.
  (let ((slime-current-thread t))
    (slime-eval-async form
      (pcase-lambda (`(,message ,breakpoints))
        (slime-py--show-breakpoints breakpoints)
        (message "%s" message))
      package)))

(defun slime-py-toggle-breakpoint ()
  "Toggle a breakpoint on the current line.
If there is no code on it, use the next line with code, and on a def the
first line of its body."
  (interactive)
  (unless buffer-file-name
    (user-error "Buffer is not visiting a file"))
  (slime-py--change-breakpoint
   `(breakpoints:toggle-line-and-list ,(slime-to-lisp-filename buffer-file-name)
     ,(line-number-at-pos nil t))
   "__main__"))

(defun slime-py--break-on-entry (name)
  "Set a breakpoint on the function, class or callable called NAME."
  (slime-py--change-breakpoint `(breakpoints:break-on-entry-and-list ,name)))

(defun slime-py--toggle-break-on-entry (name)
  "Toggle the breakpoint on the function, class or callable called NAME."
  (slime-py--change-breakpoint `(breakpoints:break-on-entry-and-list ,name t)))

(defun slime-py--reinstall-breakpoint (name)
  "Enable the breakpoint called NAME."
  (slime-py--change-breakpoint `(breakpoints:reinstall-and-list ,name)))

(defun slime-py--reinstall-all-breakpoints ()
  "Enable all breakpoints."
  (slime-py--change-breakpoint '(breakpoints:reinstall-and-list) "__main__"))

;; The originals don't show why a breakpoint can't be set, and wait for replies
;; after enabling one, when running code could already hit it
(advice-add 'slime-break-on-entry :override #'slime-py--break-on-entry)
(advice-add 'slime-step-on-entry :override #'slime-py--break-on-entry)
(advice-add 'slime-toggle-breakpoint :override #'slime-py--toggle-break-on-entry)
(advice-add 'slime-reinstall-breakpoint :override #'slime-py--reinstall-breakpoint)
(advice-add 'slime-reinstall-all-breakpoints
            :override #'slime-py--reinstall-all-breakpoints)

(defun slime-py--insert-breakpoints ()
  "Insert a line for each breakpoint, and buttons to act on them."
  (if (null slime-py--breakpoints)
      (insert "There are no breakpoints installed.")
    (dolist (breakpoint slime-py--breakpoints)
      (let ((name (plist-get breakpoint :name))
            (enabled (plist-get breakpoint :enabled)))
        (insert-button (if enabled "[Enabled] " "[Disabled]")
                       'action (lambda (_)
                                 (if enabled
                                     (slime-disable-breakpoint name)
                                   (slime-reinstall-breakpoint name)))
                       'follow-link t)
        (insert " ")
        (insert-button (if (string-prefix-p "/" name) (abbreviate-file-name name) name)
                       'action (lambda (_)
                                 (slime-py--goto-location (plist-get breakpoint :location)))
                       'follow-link t)
        (insert "\n")))
    (insert "\n")
    (cl-loop for (label command) in '(("Remove all" slime-remove-all-breakpoints)
                                      ("Disable all" slime-disable-all-breakpoints)
                                      ("Reinstall all" slime-reinstall-all-breakpoints))
             do (let ((command command))
                  (insert-button label
                                 'face 'slime-breakpoints-button
                                 'action (lambda (_) (funcall command))
                                 'follow-link t))
             (insert " "))))
(advice-add 'slime-breakpoints--update-breakpoints-buffer-contents
            :override #'slime-py--insert-breakpoints)
;; It doesn't refresh a buffer that already exists
(advice-add 'slime-list-breakpoints :before #'slime-py--refresh-breakpoints)

(keymap-set slime-breakpoints-command-map "b" #'slime-py-toggle-breakpoint)
(keymap-set python-base-mode-map "C-c b" 'slime-breakpoints-command-map)

(defun slime-py--inspector-update (form)
  "Evaluate FORM, which returns new inspector contents, and show them."
  (slime-eval-async form
    (let ((point (slime-inspector-position)))
      (lambda (parts)
        (slime-open-inspector parts point)))))

;;; Inspector views

(autoload 'slime-py--insert-ai-explanation "slime-py-ai")

(defun slime-py--insert-views (views)
  "Insert the names of VIEWS at the end of the inspector title.
Each view is a list (NAME CURRENT ACTION-ID).  Insert nothing if there is
only one, as there is nothing to switch to."
  (when (cdr views)
    (save-excursion
      (goto-char (point-min))
      (end-of-line)
      (insert (propertize " │" 'face 'shadow))
      (cl-loop for (name current id) in views
               for separator = " " then "  "
               do (insert separator)
               (slime-insert-propertized
                (list 'slime-action-number id
                      'mouse-face 'highlight
                      'face (if current 'bold 'shadow))
                name)))))

(defun slime-py--inspector-ispec (ispec)
  "Insert ISPEC if it's one specific to Swanky Python, else return nil."
  (slime-dcase ispec
    ((:views views)
     (slime-py--insert-views views)
     t)
    ((:ai-explanation prompt state-id text images)
     (slime-py--insert-ai-explanation prompt state-id text images)
     t)
    (t nil)))

(add-hook 'slime-inspector-ispec-functions 'slime-py--inspector-ispec)

(defun slime-py--view-key (name used)
  "Return a key for view NAME that is not in USED.
Prefer the letters of NAME, then digits."
  (cl-loop for char across (concat (downcase name) name "123456789")
           for key = (string char)
           when (and (string-match-p "[[:alnum:]]" key)
                     (not (member key used)))
           return key))

(defun slime-py--inspector-view-suffixes (_children)
  "Return a suffix for each view of the inspected object."
  (let (used)
    (transient-parse-suffixes
     'slime-py-inspector-views
     (cl-loop for (name current) in (slime-eval '(inspector:inspector-views))
              for key = (slime-py--view-key name used)
              do (push key used)
              collect (list key
                            (propertize name 'face (if current
                                                       'transient-value
                                                     'transient-inactive-value))
                            (let ((name name))
                              (lambda ()
                                (interactive)
                                (slime-py--inspector-update
                                 `(inspector:set-inspector-view ,name)))))))))

(transient-define-prefix slime-py-inspector-views ()
  "Select a view of the inspected object."
  [:description "Views"
   :class transient-column
   :setup-children slime-py--inspector-view-suffixes])

(defun slime-py-inspector-view-source ()
  "Show the definition of the current inspector view in another window."
  (interactive)
  (slime-eval-async '(inspector:inspector-view-source)
    (lambda (location) (slime-py--goto-location location 'window))))

;;; Inspector view options

(defclass slime-py--filter-option (transient-switch)
  ((format :initform " %k %d"))
  "Class for boolean inspector options.")

(cl-defmethod transient-infix-set :after ((_obj slime-py--filter-option) _value)
  "Set filter options on change."
  (slime-py--set-filter-options))

(cl-defmethod transient-format-description ((obj slime-py--filter-option))
  "Bold the description for enabled options in OBJ."
  (propertize (transient--get-description obj) 'face
              (if (oref obj value)
                  'transient-value
                'transient-inactive-value)))

(defun slime-py--set-filter-options ()
  "Send the options enabled in the transient and refresh inspector."
  (slime-py--inspector-update
   `(inspector:set-filter-options ',(transient-args 'slime-py-inspector-options))))

(defun slime-py--inspector-option-suffixes (_children)
  "Return a switch for each option of the current view."
  (transient-parse-suffixes
   'slime-py-inspector-options
   (cl-loop for (key description) in (slime-eval '(inspector:inspector-view-options))
            collect (list key description key
                          :class 'slime-py--filter-option
                          :transient 'transient--do-call))))

(defun slime-py--inspector-option-values (prefix)
  "Initialize the value of PREFIX to the enabled options of the current view."
  (oset prefix value
        (cl-loop for (key _ enabled) in (slime-eval '(inspector:inspector-view-options))
                 when enabled collect key)))

(transient-define-suffix slime-py--reset-inspector-options ()
  "Clear all options and refresh inspector."
  :transient 'transient--do-call
  (interactive)
  (transient-reset)
  (slime-py--set-filter-options))

(transient-define-prefix slime-py-inspector-options ()
  "Toggle the options of the current inspector view."
  :init-value #'slime-py--inspector-option-values
  [:description "Options"
   :class transient-column
   :setup-children slime-py--inspector-option-suffixes]
  [("r" "reset" slime-py--reset-inspector-options)
   ("q" "quit" transient-quit-one)]
  (interactive)
  (if (slime-eval '(inspector:inspector-view-options))
      (transient-setup 'slime-py-inspector-options)
    (message "No options")))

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
        slime-breakpoints-display-fringe-indicators nil ; we show our own
        slime-help-package-format "This is a Python module with %d identifiers."
        slime-help-system-format "This is a Python package distribution with %d dependencies."
        slime-help-systems-buffer-name "*slime-help: registered Python package distributions*"
        slime-help-packages-buffer-name "*slime-help: Python modules*"
        slime-help-print-case 'identity
        slime-help-verbose t
        slime-autodoc--relevant-hooks '(python-ts-mode-hook slime-repl-mode-hook)
        slime-repl-banner-function 'slime-py-repl-banner)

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
        (treesit-parser-create 'python)
        (add-hook 'after-change-functions #'slime-py--repl-update-parser nil t)
        (setq-local comment-start "# "
                    comment-start-skip "#+\\s-*"
                    indent-line-function 'slime-py--repl-indent-line
                    indent-tabs-mode nil
                    ;; don't fontify buffer outside of REPL inputs
                    font-lock-fontify-region-function #'ignore
                    font-lock-unfontify-region-function #'ignore
                    comint-indirect-setup-function (lambda ()
                                                     (delay-mode-hooks (python-ts-mode))))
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
  (interactive (list (let* ((p (ignore-errors
                                 (slime-eval `(swank::guess-package ,(slime-current-package)))))
                            (p (and (not (equal p (slime-lisp-package))) p)))
                       (slime-read-package-name "Package: " p)))))
(advice-add 'slime-repl-set-package :before 'slime-py--repl-set-package)
(set-keymap-parent slime-repl-mode-map python-base-mode-map)
(keymap-set slime-repl-mode-map "DEL" (slime-py--run-fun-restricted-to-repl-input
                                       #'python-indent-dedent-line-backspace))
(keymap-set slime-repl-mode-map "<backtab>" (slime-py--run-fun-restricted-to-repl-input
                                             #'python-indent-dedent-line))
(derived-mode-set-parent 'slime-repl-mode 'python-base-mode)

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
      (when-let* ((open-paren (cadr (syntax-ppss))))
        (save-excursion
          (goto-char open-paren)
          (forward-sexp)
          (buffer-substring-no-properties open-paren (point)))))))
(advice-add 'slime-autodoc--parse-context :override 'slime-py--arglist)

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

  (unless (memq 'slime-company-maybe-enable slime-mode-hook)
    (slime-company-init))
  (add-to-list 'slime-company-major-modes 'python-base-mode)
  (add-to-list 'company-backends 'company-slime)
  ;; for doom emacs
  (when (boundp '+company-backend-alist)
    (add-to-list '+company-backend-alist '(python-base-mode company-slime)))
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

(add-hook 'python-base-mode-hook 'slime-editing-mode)
(add-hook 'python-base-mode-hook 'slime-lisp-mode-hook)

(defun slime-py--in-string-p ()
  "Return non-nil if point is inside a python string."
  (nth 3 (funcall (slime-py--run-fun-restricted-to-repl-input #'syntax-ppss))))

(defun slime-py-filename-completion ()
  "Complete a filename when point is inside a python string."
  (when (slime-py--in-string-p)
    (let ((comint-completion-addsuffix '("/" . "")))
      (comint-filename-completion))))

(defun slime-py-complete-symbol ()
  "Complete the python symbol at point, unless point is inside a string."
  (unless (slime-py--in-string-p)
    (let ((beg (slime-symbol-start-pos))
          (end (slime-symbol-end-pos)))
      (cl-list* beg end
                (slime-format-completions
                 (car (slime-fuzzy-completions
                       (buffer-substring-no-properties beg end))))))))

(setopt slime-completion-at-point-functions
        '(slime-py-filename-completion slime-py-complete-symbol))

(defslimefun slime-py-rpc-position-contents-filename ()
  "Return the current position, buffer contents, and filename.  In a
repl, filename is nil,  buffer is the current input, and position is relative to
the start of the current prompt."
  (with-current-buffer (window-buffer (selected-window))
    (when (derived-mode-p 'python-base-mode)
      (save-restriction
        (widen)
        (if-let* ((filename (buffer-file-name)))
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
          (let ((slime-current-thread t))
            (slime-eval `(swank:interactive-eval ,statement)))
          (message "added: %s" statement))))))

(defslimefun slime-py--inspector-reinspect (parts)
  "Show PARTS from python in the inspector, if it's still open.
Keeps the position and scrolling in the inspector, and the selected
window and buffer."
  (when-let* ((buffer (get-buffer (slime-buffer-name :inspector))))
    (with-current-buffer buffer
      (let* ((window (get-buffer-window buffer t))
             (point (save-excursion
                      (when window (goto-char (window-point window)))
                      (slime-inspector-position)))
             (start-line (when window (line-number-at-pos (window-start window)))))
        (save-window-excursion
          (slime-open-inspector parts point))
        (when window
          (set-window-point window (point))
          (save-excursion
            (goto-char (point-min))
            (forward-line (1- start-line))
            (set-window-start window (point) t)))))))

(defun slime-py-describe-presentation (presentation)
  "Open slime-help for PRESENTATION.
Shows the object itself if it's a module, class or function, otherwise its type."
  (slime-help-symbol (slime-eval `(swank-help:help-name
                                   (cl:nth-value 0
                                                 (swank:lookup-presented-object
                                                  ',(slime-presentation-id presentation)))))))
(advice-add 'slime-describe-presentation :override 'slime-py-describe-presentation)

(defun slime-py-inspector-describe ()
  "Open slime-help for the currently inspected object.
Shows the object itself if it's a module, class or function, otherwise its type."
  (interactive)
  (slime-help-symbol (slime-eval '(inspector:inspectee-help-name))))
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
      (slime-symbol-at-point)))
   prefix))

(defun slime-py-whos ()
  "Show the current global variables."
  (interactive)
  (slime-eval-async '(inspector:inspect-globals) 'slime-open-inspector))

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

(defun slime-py-edit-definition (&optional name where)
  "Lookup the definition of the NAME, default to name at point.
Open in WHERE or current buffer."
  (interactive)
  (slime-eval-async (if name
                        `(swank:find-definition-for-thing
                          (swank-common:resolve-name ,name))
                      `(swank:find-definition))
    (lambda (location) (slime-py--goto-location location where))))

(defun slime-py--goto-location (location &optional where)
  "Push the definition stack and pop to LOCATION in WHERE."
  (if location
      (progn
        (slime-push-definition-stack)
        (slime-pop-to-location location where))
    (message "Definition not found.")))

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

(defun slime-py--outermost-defun-name ()
  "Return the name of the outermost function or class containing point."
  (let ((node (slime-py--outermost-defun)))
    (unless node
      (user-error "Not in a function or class"))
    (treesit-node-text (treesit-node-child-by-field-name node "name") t)))

(defun slime-py-call-defun ()
  "Insert a call to the function defined around point into the REPL."
  (interactive)
  (let* ((module (slime-eval `(swank::guess-package ,(slime-current-package))))
         (repl-module (slime-lisp-package))
         (function (slime-py--outermost-defun-name)))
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

(defun slime-py--assignment-target ()
  "Return the name assigned by the top-level statement at point, or nil."
  (let* ((statement (slime-py--top-level-statement))
         (assignment (and (equal "expression_statement" (slime-py--node-type statement))
                          (treesit-node-child statement 0 t)))
         (target (and (equal "assignment" (slime-py--node-type assignment))
                      (treesit-node-child-by-field-name assignment "left"))))
    (and (equal "identifier" (slime-py--node-type target))
         (treesit-node-text target t))))

(defun slime-py-definition-at-point (&optional only-functional)
  "Return the qualified name of the definition at point, like Class.method.
Functions nested in functions aren't reachable, so the name ends at the
outermost function.  Outside any definition, use a top-level assignment's
target.  With ONLY-FUNCTIONAL, the definition must be a function."
  (let ((node (treesit-node-at (point)))
        defs)
    (while (setq node (treesit-parent-until
                       node (lambda (n)
                              (member (treesit-node-type n)
                                      '("function_definition" "class_definition"
                                        "decorated_definition")))))
      (let ((def (if (equal "decorated_definition" (treesit-node-type node))
                     (treesit-node-child-by-field-name node "definition")
                   node)))
        (unless (and defs (treesit-node-eq def (car defs)))
          (push def defs))))
    (let* ((n (seq-position defs "function_definition"
                            (lambda (def type) (equal type (treesit-node-type def)))))
           (path (if n (seq-take defs (1+ n)) defs)))
      (cond ((and path (or n (not only-functional)))
             (mapconcat (lambda (def)
                          (treesit-node-text (treesit-node-child-by-field-name def "name") t))
                        path "."))
            (only-functional (user-error "Not in a function"))
            ((slime-py--assignment-target))
            (t (user-error "Not in a definition"))))))

(advice-add 'slime-definition-at-point :override #'slime-py-definition-at-point)

;;;; Selector

(def-slime-selector-method ?i
                           "*slime-inspector* buffer."
                           (slime-buffer-name :inspector))

(def-slime-selector-method ?I
                           "*inferior-lisp* buffer."
                           (if (and (slime-connected-p) (slime-process))
                               (process-buffer (slime-process))
                             "*inferior-lisp*"))

(def-slime-selector-method ?l
                           "most recently visited python buffer."
                           (slime-recently-visited-buffer 'python-ts-mode))

(define-slime-contrib slime-py
  "SLIME support for python"
  (:authors "Scott Zimmermann <sczi@disroot.org>")
  (:license "GPL")
  (:slime-dependencies slime-help slime-presentations sldb-source-eval
                       slime-autodoc slime-media slime-breakpoints))

(provide 'slime-py)
;;; slime-py.el ends here
