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

(require 'python)
(require 'slime)
(require 'slime-repl)

(defun slime-highlight-sexp-at-point ()
  "Highlight the sexp at point."
  (cl-destructuring-bind (start . end)
      (slime-bounds-of-sexp-at-point)
    (slime-flash-region start end)))

(defun slime-highlight-defun-at-point ()
  "Highlight the defun at point."
  (cl-destructuring-bind (beginning end)
      (slime-region-for-defun-at-point)
    (if (<= beginning (point) end)
        (slime-flash-region beginning end)
      (error "not inside def"))))

(advice-add 'slime-eval-sexp-at-point
            :before 'slime-highlight-sexp-at-point)

(advice-add 'slime-eval-region
            :before 'slime-flash-region)

(advice-add 'slime-eval-defun
            :before 'slime-highlight-defun-at-point)

(defun --slime-py-eval-nav (nav-beginning nav-end)
  "Evaluate the region between the points from calling NAV-BEGINNING and NAV-END."
  (save-excursion
    (let ((beginning (funcall nav-beginning))
          (end (funcall nav-end)))
      (slime-eval-region beginning end))))

(defun slime-eval-python-block-at-point ()
  "Evaluate the python block the point is in."
  (interactive)
  (--slime-py-eval-nav 'python-nav-beginning-of-block 'python-nav-end-of-block))

(defun slime-eval-python-statement-at-point ()
  "Evaluate the python statement the point is in."
  (interactive)
  (--slime-py-eval-nav 'python-nav-beginning-of-statement 'python-nav-end-of-statement))

(defvar-local slime-repl-original-package nil)

(defun sldb-set-repl-to-frame ()
  "Set the repl to the stack frame at point."
  (interactive)
  (unless slime-repl-original-package
    (setq slime-repl-original-package (slime-lisp-package)))
  (slime-repl-set-package (format "[frame #%d in thread #%d]"
                                  (sldb-frame-number-at-point)
                                  slime-current-thread))
  (slime-switch-to-output-buffer))

(defun sldb-restore-repl-package-on-close (thread _level &optional _stepping)
  "Restore the repl package when the backtrace is closed.
THREAD identifies sldb buffer."
  (with-current-buffer (sldb-find-buffer thread)
      (when slime-repl-original-package
        (slime-repl-set-package slime-repl-original-package))))

(advice-add 'sldb-exit
            :before 'sldb-restore-repl-package-on-close)

(defun slime-py-set-buffer-package ()
  "Set `slime-buffer-package' to the filename.
On the python side it will translate filename to module name."
  (setq slime-buffer-package (buffer-file-name)))

(add-hook 'python-mode-hook 'slime-py-set-buffer-package)

(define-slime-contrib slime-py
  "SLIME support for python"
  (:authors "Scott Zimmermann")
  (:license "GPL"))

(provide 'slime-py)
;;; slime-py.el ends here
