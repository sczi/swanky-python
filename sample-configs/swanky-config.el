;;; swanky-config.el -*- lexical-binding: t; -*-

(add-to-list 'load-path "~/swanky_python/slimy-python")
(add-to-list 'load-path "~/slime-star")
(setq slime-contribs '(slime-py slime-fancy slime-star slime-company
                       slime-asdf slime-tramp))

(setq slime-py-help-map (make-sparse-keymap))

(after! python
  (set-repl-handler! 'python-mode #'slime-repl)
  (set-repl-handler! 'python-ts-mode #'slime-repl))

;; this needs lexical binding true to work
(defun eval-defun-at-point-and-mark (eval-defun mark &optional eval-at-mark)
  "`eval-defun' is a eval defun-at-point for your language
`mark' is the mark it will also eval
returns a lambda that eval defun at point,
then eval defun (or optionally another function) at mark"
  (lambda ()
    (interactive)
    (call-interactively eval-defun)
    (save-excursion
      (save-window-excursion
        (evil-goto-mark mark)
        (call-interactively (or eval-at-mark eval-defun))))))

(add-to-list 'evil-overriding-maps '(slime-help-map))

(map!
 "M-g g" #'slime-selector

 (:map slime-thread-control-mode-map
  :n "r" 'slime-update-threads-buffer
  :desc "toggle between threads and asyncio tasks" :m "t" #'slime-py-toggle-threads-tasks)

 (:map slime-py-help-map
  :desc "Apropos (search symbols)" "a" 'slime-help-apropos
  :desc "Package" "p" 'slime-help-package
  :desc "Class" "c" 'slime-help-class
  :desc "Function" "f" 'slime-help-function
  :desc "Bytecode" "b" 'slime-disassemble-symbol)

 (:map evil-motion-state-map
       "<tab>" nil)

 (:map slime-help-mode-map
  :n "q" 'quit-window
  :n "Q" 'slime-help-quit
  "<tab>" 'forward-button
  "<backtab>" 'backward-button)

 (:map python-base-mode-map
  "<tab>" #'company-complete
  "C-c C-v" nil
  :vo "a d" #'+evil:defun-txtobj
  :vo "i d" #'+evil:defun-txtobj
  :nvi "M-d" #'slime-eval-defun
  "M-w" #'slime-py-eval-sexp-at-point
  "M-e" #'slime-py-eval-statement-at-point
  "M-r" #'slime-eval-region
  "M-R" #'slime-py-eval-region-in-frame
  "M-b" #'slime-py-wrap-and-insert
  "M-i" #'slime-py-insert-first-arg
  "M-a" #'slime-py-append-arg
  "M-q" (eval-defun-at-point-and-mark #'slime-eval-defun ?q #'slime-py-eval-statement-at-point)
  "M-Q" (eval-defun-at-point-and-mark #'slime-eval-defun ?Q #'slime-py-eval-statement-at-point)
  :desc "Inspect last result" :localleader "l" #'slime-py-inspect-last-result
  :localleader (:prefix ("e" . "Eval")
                        "f" #'slime-compile-and-load-file)
  :localleader (:prefix ("t" . "Tracing")
                        "t" #'slime-trace-dialog-toggle-trace
                        "u" #'slime-py-trace-dialog-untrace-all)
  :desc "Help" :localleader "h" slime-py-help-map
  :desc "Inspect" :localleader "I" #'slime-inspect
  :desc "Thread view" :localleader "T" #'slime-list-threads
  :localleader "i p" #'slime-py-import-symbol-at-point
  :localleader "w" #'slime-py-whos
  :localleader "y" #'slime-py-kill-last-result
  :localleader (:prefix ("p" . "Profiling")
                        "s" #'slime-py-profile-start
                        "p" #'slime-py-profile-stop
                        "e" #'slime-py-profile-next-eval-prefix
                        "c" #'slime-py-profile-clear-highlights)
  :localleader (:prefix ("r" . "repl")
                        "s" #'slime-repl-set-package
                        "S" #'slime-sync-package-and-default-directory
                        "d" #'slime-set-default-directory
                        "p" #'slime-repl-push-package
                        "P" #'slime-repl-pop-package)
  :localleader (:prefix ("f" . "reFactorings")
                        "v" #'slime-py-extract-variable
                        "f" #'slime-py-extract-function
                        "i" #'slime-py-refactor-inline
                        "r" #'slime-py-refactor-rename))

 (:map flamegraph-mode-map
  :n "g r" #'flamegraph-redraw
  :n "d" #'flamegraph-describe
  :n "RET" #'flamegraph-zoom
  :n "o" #'flamegraph-find-source
  :n "C-o" #'flamegraph-back
  :n [C-i] #'flamegraph-forward
  :n "T" #'flamegraph-zoom-reset
  :n "u" #'flamegraph-zoom-out))

(set-lookup-handlers! '(python-ts-mode slime-repl-mode)
  :documentation 'slime-py-help-symbol
  :definition 'slime-edit-definition)

(setopt slime-default-lisp 'uv-python
        +file-templates-inhibit t
        slime-company-completion 'fuzzy
        slime-fuzzy-default-completion-ui t)

(add-hook! 'python-ts-mode-hook
           ;; #'importmagic-mode
           (setq-local treesit-sexp-thing nil ; to fix % in evil
                       flycheck-checker 'python-flake8)
           (map! :map evil-motion-state-map
                 "(" #'python-nav-backward-statement
                 ")" #'python-nav-forward-statement))

;; these need to be in after! slime, otherwise evil-collection overrides them
(after! slime
  (map! (:map slime-inspector-mode-map
         :n [C-i] 'slime-inspector-next
         :n "g r" 'slime-inspector-reinspect
         :n "g o" 'slime-py-inspector-options
         :n "g v" 'slime-py-inspector-views
         :n "g s" 'slime-py-inspector-view-source
         :n "g n" 'slime-py-ai-inspector-view
         :n "g q" 'slime-py-ai-inspector-question
         :n "d" 'slime-inspector-describe
         (:leader "m h" slime-py-help-map))

        (:map sldb-mode-map
         :n "A" #'slime-py-autodebug
         :n "r" #'slime-py-set-repl-to-frame
         :n "o" #'sldb-show-source
         :n "O" #'sldb-out
         :n "Q" #'sldb-kill-all-buffers
         :n "B" nil
         :n "1" nil :n "2" nil :n "3" nil
         :n "4" nil :n "5" nil :n "6" nil
         :n "7" nil :n "8" nil :n "9")))
(after! slime-help
  (set-face-foreground 'slime-help-info "blue"))

;; so that slime-autodoc will already be enabled for the first python-mode
;; buffer we open
(slime-setup)
