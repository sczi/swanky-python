;;; swanky-config.el -*- lexical-binding: t; -*-

(add-to-list 'load-path "~/research/swanky_python/slimy-python")
(add-to-list 'load-path "~/slime-star")
(setq slime-contribs '(slime-py slime-fancy slime-star
                       slime-company slime-asdf slime-sprof))

(setq slime-py-help-map (make-sparse-keymap))

(after! python
  (set-repl-handler! 'python-mode #'slime-repl))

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

(map! (:map sldb-mode-map
            :n "r" #'sldb-set-repl-to-frame
            "s" #'sldb-show-source
            :n "0" nil :n "1" nil :n "2" nil
            :n "3" nil :n "4" nil :n "5" nil
            :n "6" nil :n "7" nil :n "8" nil :n "9")

      (:map slime-thread-control-mode-map
       :desc "toggle between threads and asyncio tasks" :m "t" #'slime-py-toggle-threads-tasks)

      (:map evil-snipe-override-local-mode-map
       :m "f" nil
       :m "t" nil
       :map slime-py-help-map
       :desc "Apropos (search symbols)" "a" 'slime-help-apropos
       :desc "Package" "p" 'slime-help-package
       :desc "Class" "c" 'slime-help-class
       :desc "Function" "f" 'slime-help-function)

      (:map slime-inspector-mode-map
            "g f" 'slime-inspector-filter
            (:leader "m h" slime-py-help-map))

      (:map python-mode-map
       "<tab>" #'company-complete
       "C-c C-v" nil
       :nvi "M-d" #'slime-eval-defun
       "M-w" #'slime-eval-sexp-at-point
       "M-e" #'slime-eval-python-statement-at-point
       "M-r" #'slime-eval-region
       "M-R" #'slime-py-eval-region-in-frame
       "M-b" #'slime-eval-python-block-at-point
       "M-c" #'slime-py-eval-class
       "M-q" (eval-defun-at-point-and-mark #'slime-eval-defun ?q #'slime-eval-python-statement-at-point)
       "M-Q" (eval-defun-at-point-and-mark #'slime-eval-defun ?Q #'slime-eval-python-statement-at-point)
       :desc "Inspect last result" :localleader "l" #'slime-inspect-last-result
       :localleader (:prefix ("e" . "Eval")
                             "f" #'slime-compile-and-load-file)
       :desc "Help" :localleader "h" slime-py-help-map
       :desc "Inspect" :localleader "I" #'slime-inspect
       :desc "Thread view" :localleader "T" #'slime-list-threads
       :localleader "i i" #'importmagic-fix-imports
       :localleader "i m" #'importmagic-mode
       :localleader "i p" #'importmagic-fix-symbol-at-point
       :localleader (:prefix ("r" . "repl")
                     :localleader "s" #'slime-repl-set-package
                     :localleader "S" #'slime-sync-package-and-default-directory
                     :localleader "p" #'slime-repl-push-package
                     :localleader "P" #'slime-repl-pop-package))

      (:map slime-repl-mode-map
       "<tab>" #'company-complete
       :desc "Inspect last result" :localleader "l" #'slime-inspect-last-result
       :localleader "s" #'slime-repl-set-package
       :localleader "p" #'slime-repl-push-package
       :localleader "P" #'slime-repl-pop-package))

(set-lookup-handlers! '(python-mode slime-repl-mode)
  :documentation 'slime-py--doc-helper
  :definition 'slime-edit-definition)

(setopt slime-default-lisp 'uv-python
        +file-templates-inhibit t)

(add-hook! 'python-mode-hook
           ;; #'importmagic-mode
           (setq flycheck-checker 'python-flake8)
           (map! :map evil-motion-state-map
                 "(" #'python-nav-backward-statement
                 ")" #'python-nav-forward-statement))

(slime-setup)
(set-face-foreground 'slime-help-info "blue")
