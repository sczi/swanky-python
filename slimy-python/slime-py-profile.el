;;; slime-py-profile.el --- Sampling profiler for slime-py -*- lexical-binding: t; -*-

;;; Commentary:

;; A sampling profiler for Python, built on Python's `profiling.sampling'.
;; `slime-py-profile-start' starts sampling, and `slime-py-profile-stop'
;; shows the profile as a `profiler-report-mode' call tree, and highlights
;; source buffers: each sampled line gets a faint background by its share of
;; the samples, and the expressions sampled running get a stronger one.
;; `slime-py-profile-next-eval-prefix' profiles just the evaluation done by
;; the command it reads, such as `slime-py-eval-statement-at-point'.
;; `slime-py-profile-flamegraph' shows it as a flame graph, if the flamegraph
;; package (from NonGNU ELPA) is installed.

;;; Code:

(require 'cl-lib)
(require 'color)
(require 'profiler)
(require 'slime)
(require 'slime-help)
(require 'slime-py-common)

(declare-function evil-define-minor-mode-key "evil-core" (state mode key def &rest bindings))
(declare-function flamegraph-find-profile "flamegraph" (filename))

(defgroup slime-py-profile nil
  "Sampling profiler for Python."
  :group 'slime
  :prefix "slime-py-profile-")

(defcustom slime-py-profile-mode 'cpu
  "What to sample: threads running or waiting to, all threads, or asyncio tasks.
The async modes see only code run in asyncio tasks: async-running the
task each event loop is running, async-all every task, awaiting or not."
  :type '(choice (const :tag "Running threads (CPU)" cpu)
          (const :tag "All threads (wall clock)" wall)
          (const :tag "Running asyncio tasks" async-running)
          (const :tag "All asyncio tasks" async-all)))

(defcustom slime-py-profile-interval 1000
  "Microseconds between samples."
  :type 'natnum)

(defcustom slime-py-profile-include-swank nil
  "Whether to include swank's own frames and threads in profiles."
  :type 'boolean)

(defcustom slime-py-profile-eval-functions
  '(swank:eval-region swank:eval-regions swank:interactive-eval
    swank:interactive-eval-region swank:eval-and-grab-output
    swank-repl:listener-eval)
  "The swank functions `slime-py-profile-next-eval-prefix' profiles a call of."
  :type '(repeat symbol))

(defface slime-py-profile-hot
  '((((background dark)) :background "#ff6a3d")
    (t :background "#ffb090"))
  "The background of the hottest code in profiled buffers.
Cooler code is highlighted with a blend of this and the default background.")

(defvar slime-py-profile--last nil
  "The last profile, as python reported it.")

(defun slime-py-profile--last ()
  "Return the last profile, or signal an error if there is none."
  (or slime-py-profile--last
      (user-error "No profile yet: use `slime-py-profile-start' and `slime-py-profile-stop'")))

;;; Commands

(defun slime-py-profile--read-mode ()
  "Return the profile mode: asked with a prefix arg, else `slime-py-profile-mode'."
  (if current-prefix-arg
      (intern (completing-read "Profile mode: " '("cpu" "wall" "async-running" "async-all") nil t))
    slime-py-profile-mode))

(defun slime-py-profile--start-form (mode)
  "Return the form to start profiling in MODE."
  `(profiler:start-profiling ,(symbol-name (or mode slime-py-profile-mode))
    ,slime-py-profile-interval
    ,slime-py-profile-include-swank))

(defun slime-py-profile-start (&optional mode)
  "Start profiling in MODE, `slime-py-profile-mode' or asked with a prefix arg."
  (interactive (list (slime-py-profile--read-mode)))
  (slime-eval-async (slime-py-profile--start-form mode)
    (lambda (message) (message "%s" message))))

(defun slime-py-profile--show (profile)
  "Make PROFILE the last one, highlight the profiled buffers, and show the report."
  (setq slime-py-profile--last profile)
  (slime-py-profile--highlight profile)
  (slime-py-profile-report))

(defun slime-py-profile-stop ()
  "Stop profiling, highlight the profiled buffers, and show the report."
  (interactive)
  (slime-py-profile--show (slime-eval '(profiler:stop-profiling))))

;;; Profiling the next evaluation

(defvar slime-py-profile--next-eval nil
  "The mode to profile the next evaluation in, while reading its command.")

(defun slime-py-profile-next-eval-prefix (mode)
  "Read a command and profile the evaluation it does, in MODE.
MODE is `slime-py-profile-mode', or asked with a prefix arg."
  (interactive (list (slime-py-profile--read-mode)))
  (let* ((keys (read-key-sequence (format "[profile %s] " mode)))
         (command (or (key-binding keys t)
                      (user-error "%s is undefined" (key-description keys))))
         (slime-py-profile--next-eval mode)
         (current-prefix-arg nil))      ; the prefix arg was for us
    (call-interactively command)))

(defun slime-py-profile--wrap-eval (event)
  "Profile EVENT, if it's an evaluation awaited by the prefix command.
That command is `slime-py-profile-next-eval-prefix'.  Return non-nil if
so, having sent EVENT profiled instead."
  (pcase event
    (`(:emacs-rex ,form ,package ,thread ,continuation)
     (when (and slime-py-profile--next-eval
                (memq (car-safe form) slime-py-profile-eval-functions))
       (let ((start (slime-py-profile--start-form slime-py-profile--next-eval)))
         (setq slime-py-profile--next-eval nil)
         (slime-dispatch-event
          `(:emacs-rex
            (cl:list ,start
                     (cl:unwind-protect
                      (cl:list ,form (profiler:stop-profiling))
                      (cl:and (profiler:profiling-p) (profiler:stop-profiling))))
            ,package ,thread
            ,(lambda (result)
               (pcase result
                 (`(:ok (,_ (,value ,profile)))
                  (slime-py-profile--show profile)
                  (funcall continuation `(:ok ,value)))
                 (_ (funcall continuation result)))))
          slime-dispatching-connection)
         t)))))

(add-hook 'slime-event-hooks #'slime-py-profile--wrap-eval)

(defun slime-py-profile-report ()
  "Show the last profile as a call tree."
  (interactive)
  (with-current-buffer (profiler-report-profile
                        (slime-py-profile--profiler-profile (slime-py-profile--last)))
    (slime-py-profile-report-minor-mode)))

(defun slime-py-profile--frame (function)
  "Return how to show FUNCTION in a flame graph, with its location if it has one."
  (let ((file (plist-get function :file)))
    (replace-regexp-in-string
     "[;\n]" " "
     (if (string-prefix-p "<" file)
         (plist-get function :name)
       (format "%s (%s:%d)" (plist-get function :qualname)
               (slime-from-lisp-filename file) (plist-get function :line))))))

(defun slime-py-profile-flamegraph ()
  "Show the last profile as a flame graph."
  (interactive)
  (unless (require 'flamegraph nil t)
    (user-error "Install flamegraph from NonGNU ELPA for flame graphs"))
  (let* ((profile (slime-py-profile--last))
         (frames (vconcat (mapcar #'slime-py-profile--frame (plist-get profile :functions))))
         (file (expand-file-name (format-time-string "swanky-profile-%H%M%S.folded")
                                 temporary-file-directory)))
    (with-temp-file file
      (pcase-dolist (`(,count . ,ids) (plist-get profile :stacks))
        (insert (mapconcat (lambda (id) (aref frames id)) ids ";")
                (format " %d\n" count))))
    (flamegraph-find-profile file)))

;; Replace the Common Lisp profiling entries in the `slime-easy-menu' spec, which
;; slime-repl rebuilds its menu from for each new REPL, then rebuild the menu
;; `slime-mode-map' was given at load.
(setcdr (assoc "Profiling" slime-easy-menu)
        '(["Start Python profiler" slime-py-profile-start (slime-connected-p)]
          ["Stop and report" slime-py-profile-stop (slime-connected-p)]
          ["Profile next evaluation" slime-py-profile-next-eval-prefix (slime-connected-p)]
          ["Report last profile" slime-py-profile-report slime-py-profile--last]
          ["Flame graph of last profile" slime-py-profile-flamegraph
           (and slime-py-profile--last (locate-library "flamegraph"))]
          ["Clear profile highlights" slime-py-profile-clear-highlights]))
(easy-menu-define menubar-slime slime-mode-map "SLIME" slime-easy-menu)

;;; Report

(defun slime-py-profile--profiler-profile (profile)
  "Return PROFILE, from python, as a profile for `profiler-report-profile'."
  (let* ((entries (vconcat (mapcar (lambda (function)
                                     ;; profiler compares entries with `eq',
                                     ;; so each function needs just one
                                     (propertize (plist-get function :name)
                                                 'slime-py-profile-function function))
                                   (plist-get profile :functions))))
         (stacks (plist-get profile :stacks))
         ;; a nil last slot, else profiler takes it as a truncated backtrace
         (depth (1+ (apply #'max 0 (mapcar (lambda (stack) (length (cdr stack))) stacks))))
         (log (make-hash-table :test 'equal)))
    (pcase-dolist (`(,count . ,ids) stacks)
      (let ((backtrace (make-vector depth nil)))
        (cl-loop for id in (reverse ids)  ; leaf first
                 for i from 0
                 do (aset backtrace i (aref entries id)))
        (puthash backtrace (+ count (gethash backtrace log 0)) log)))
    (profiler-make-profile :type 'cpu :log log :timestamp (current-time) :diff-p nil)))

(defun slime-py-profile--function-at-point ()
  "Return the plist of the function at point in a report."
  (let ((entry (and (profiler-report-calltree-at-point)
                    (profiler-calltree-entry (profiler-report-calltree-at-point)))))
    (and (stringp entry)
         (get-text-property 0 'slime-py-profile-function entry))))

(defun slime-py-profile-find-entry (&optional event)
  "Go to the source of the function at point, or at EVENT if clicked."
  (interactive (list last-nonmenu-event))
  (when (mouse-event-p event)
    (posn-set-point (event-end event)))
  (if-let* ((location (plist-get (slime-py-profile--function-at-point) :location)))
      (slime-py--goto-location location 'window)
    (message "No source for this function")))

(defun slime-py-profile-describe-entry ()
  "Describe the function at point."
  (interactive)
  (if-let* ((name (plist-get (slime-py-profile--function-at-point) :help)))
      (slime-help-symbol name)
    (message "No help for this function")))

(defvar-keymap slime-py-profile-report-minor-mode-map
  "<remap> <profiler-report-find-entry>" #'slime-py-profile-find-entry
  "<remap> <profiler-report-describe-entry>" #'slime-py-profile-describe-entry
  "F" #'slime-py-profile-flamegraph)

(define-minor-mode slime-py-profile-report-minor-mode
  "Make a `profiler-report-mode' buffer show a Python profile."
  :keymap slime-py-profile-report-minor-mode-map)

(with-eval-after-load 'evil
  (evil-define-minor-mode-key 'normal 'slime-py-profile-report-minor-mode
    "F" #'slime-py-profile-flamegraph))

;;; Highlights

(defvar slime-py-profile--highlighted nil
  "The profile highlighted in source buffers, also as they're visited.")

(defvar slime-py-profile--overlays nil
  "The overlays highlighting the profile.")

(defun slime-py-profile--color (intensity)
  "Return the color INTENSITY, from 0 to 1, of the way to `slime-py-profile-hot'."
  (let ((background (or (color-name-to-rgb (face-background 'default nil t))
                        (if (eq (frame-parameter nil 'background-mode) 'dark)
                            '(0.0 0.0 0.0)
                          '(1.0 1.0 1.0))))
        (hot (color-name-to-rgb (face-background 'slime-py-profile-hot nil t)))
        (step (/ (round (* 10 intensity)) 10.0)))  ; few colors, as consistent
    (apply #'color-rgb-to-hex (append (color-blend hot background step) '(2)))))

(defun slime-py-profile--overlay (start end face priority self cum samples)
  "Highlight START to END with FACE and PRIORITY, for SELF and CUM of SAMPLES."
  (let ((overlay (make-overlay start end)))
    (overlay-put overlay 'slime-py-profile t)
    (overlay-put overlay 'face face)
    (overlay-put overlay 'priority priority)
    (overlay-put overlay 'help-echo (format "self %.1f%%  cumulative %.1f%%"
                                            (/ (* 100.0 self) samples)
                                            (/ (* 100.0 cum) samples)))
    (push overlay slime-py-profile--overlays)))

(defun slime-py-profile--remove-overlays ()
  "Remove the profile highlights of the current buffer."
  (dolist (overlay slime-py-profile--overlays)
    (when (eq (overlay-buffer overlay) (current-buffer))
      (delete-overlay overlay)))
  (setq slime-py-profile--overlays (seq-filter #'overlay-buffer slime-py-profile--overlays)))

(defun slime-py-profile--position (line col)
  "Return the position of character COL of LINE, or its end if it's shorter."
  (slime-py--goto-line line)
  (min (+ (pos-bol) col) (pos-eol)))

(defun slime-py-profile--highlight-buffer (file)
  "Highlight the current buffer with FILE, a plist of the profile's :files.
Skip lines that changed since they were profiled."
  (slime-py-profile--remove-overlays)
  (let* ((profile slime-py-profile--highlighted)
         (files (plist-get profile :files))
         (samples (plist-get profile :samples))
         (max-cum (apply #'max 1 (cl-loop for file in files
                                          append (mapcar #'caddr (plist-get file :lines)))))
         (max-self (apply #'max 1 (cl-loop for file in files
                                           append (mapcar (lambda (span) (nth 4 span))
                                                          (plist-get file :spans)))))
         changed)
    (save-excursion
      (save-restriction
        (pcase-dolist (`(,line ,self ,cum ,text) (plist-get file :lines))
          (slime-py--goto-line line)
          (if (not (equal text (buffer-substring-no-properties (pos-bol) (pos-eol))))
              (push line changed)
            (slime-py-profile--overlay
             (pos-bol) (min (1+ (pos-eol)) (point-max))
             `(:background ,(slime-py-profile--color
                             (* 0.45 (/ (log (1+ cum)) (log (1+ max-cum)))))
               :extend t)
             10 self cum samples)))
        (pcase-dolist (`(,line ,col ,end-line ,end-col ,self ,cum) (plist-get file :spans))
          (let ((start (slime-py-profile--position line col))
                (end (slime-py-profile--position end-line end-col)))
            (when (and (> self 0) (< start end)
                       (not (memq line changed)) (not (memq end-line changed)))
              (slime-py-profile--overlay
               start end
               `(:background ,(slime-py-profile--color (+ 0.5 (* 0.5 (/ (float self) max-self)))))
               (+ 20 (- 1000 (min 999 (- end start)))) ; inner expressions over outer
               self cum samples))))))
    (when changed
      (message "Profile: skipped %d lines of %s changed since profiling"
               (length changed) (buffer-name)))))

(defun slime-py-profile--highlight (profile)
  "Highlight PROFILE in the buffers of its files, and those visited later."
  (slime-py-profile-clear-highlights)
  (setq slime-py-profile--highlighted profile)
  (slime-py--call-in-file-buffers (plist-get profile :files)
                                  #'slime-py-profile--highlight-buffer))

(defun slime-py-profile--highlight-new-buffer ()
  "Highlight the current buffer, if it's a newly visited profiled file."
  (when-let* (((buffer-file-name))
              (file (seq-find (lambda (file)
                                (eq (current-buffer) (slime-py--file-buffer (plist-get file :file))))
                              (plist-get slime-py-profile--highlighted :files))))
    (slime-py-profile--highlight-buffer file)))

(add-hook 'python-base-mode-hook #'slime-py-profile--highlight-new-buffer)

(defun slime-py-profile-clear-highlights ()
  "Remove the profile highlights from all buffers."
  (interactive)
  (mapc #'delete-overlay slime-py-profile--overlays)
  (setq slime-py-profile--overlays nil
        slime-py-profile--highlighted nil))

(provide 'slime-py-profile)
;;; slime-py-profile.el ends here
