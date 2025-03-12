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

(define-slime-contrib slime-py
  "SLIME support for python"
  (:authors "Scott Zimmermann")
  (:license "GPL"))

(provide 'slime-py)
;;; slime-py.el ends here
