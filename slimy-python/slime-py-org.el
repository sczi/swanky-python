;;; slime-py-org.el --- ob-python integration  -*- lexical-binding: t; -*-

;; Copyright (C) 2026  Scott Zimmermann

;; Author: Scott Zimmermann <sczi@disroot.org>
;; Keywords: internal

;;; Commentary:

;; Integration with org babel

;;; Code:

(require 'cl-lib)
(require 'ob-python)
(require 'slime)
(require 'slime-repl)

(add-to-list 'org-babel-header-args:python '(module . :any))
(add-to-list 'org-babel-header-args:python '(slime . nil))

(defun slime-py--org-babel-python-send-string (module body)
  "Evaluate Python BODY in MODULE with Swank and return its output."
  (cl-destructuring-bind (output _value)
      (slime-eval `(swank:eval-and-grab-output ,body) module)
    output))

(defun slime-py--org-babel-python-execute (oldfun body params)
  "Call OLDFUN with BODY and PARAMS using Swank for :slime blocks."
  (unless (slime-connected-p)
    (user-error "SLIME is not connected"))
  (let ((module (or (cdr (assq :module params))
                    (slime-lisp-package))))
    (slime-py--org-babel-python-send-string module org-babel-python--def-format-value)
    (cl-letf (((symbol-function 'org-babel-python-initiate-session)
               (lambda (&rest _args) "slime"))
              ((symbol-function 'org-babel-comint-use-async)
               (lambda (_params) nil))
              ((symbol-function 'org-babel-python-send-string)
               (lambda (_session code)
                 (slime-py--org-babel-python-send-string module code))))
      (funcall oldfun body params))))

(defun slime-py--org-babel-execute-python (oldfun body params)
  "Run Org Babel Python BODY with Swank when PARAMS has :slime.
Call OLDFUN otherwise."
  (if (assq :slime params)
      (slime-py--org-babel-python-execute oldfun body params)
    (funcall oldfun body params)))

(advice-add 'org-babel-execute:python :around 'slime-py--org-babel-execute-python)

(provide 'slime-py-org)
;;; slime-py-org.el ends here
