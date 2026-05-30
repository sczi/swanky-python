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

(defconst slime-py--org-image-result-prefix "__slime_py_org_image__:"
  "Prefix returned from Python when an Org Babel result is an image file.")

(defconst slime-py--org-format-value "\
import swanky_python as __org_babel_swanky_python
__org_babel_orig_python_format_value = __org_babel_python_format_value
def __org_babel_python_format_value(result, result_file, result_params):
    return __org_babel_orig_python_format_value(
        __org_babel_swanky_python.swank.try_saving_image_for_org_babel(result),
        result_file,
        result_params
    )"
  "If result is an image, save it to a file and return
__slime_py_org_image__:filename")

(defun slime-py--org-babel-python-send-string (module body &optional disable_autoreload)
  "Evaluate Python BODY in MODULE with Swank and return its output."
  (cl-destructuring-bind (output _value)
      (slime-eval `(swank:eval-and-grab-output ,body :autoreload ,(not disable_autoreload)) module)
    output))

(defun slime-py--org-image-result-file (result)
  "Return the image filename encoded in RESULT, or nil."
  (when (and (stringp result)
             (string-prefix-p slime-py--org-image-result-prefix result))
    (substring result (length slime-py--org-image-result-prefix))))

(defun slime-py--org-add-result-param (params param)
  "Add PARAM to PARAMS' :result-params list in place."
  (let ((result-params-param (assq :result-params params)))
    (cond
     ((null result-params-param)
      (nconc params (list (cons :result-params (list param)))))
     ((member param (cdr result-params-param)))
     ((cdr result-params-param)
      (nconc (cdr result-params-param) (list param)))
     (t
      (setcdr result-params-param (list param))))))

(defun slime-py--org-set-file-param (params filename)
  "Set PARAMS' :file value to FILENAME in place."
  (if-let* ((file-param (assq :file params)))
      (setcdr file-param filename)
    (nconc params (list (cons :file filename)))))

(defun slime-py--org-mark-result-as-image-file (params filename)
  "Mutate PARAMS so Org inserts FILENAME as a graphics file result."
  (slime-py--org-add-result-param params "file")
  (slime-py--org-add-result-param params "graphics")
  (slime-py--org-set-file-param params filename))

(defun slime-py--org-image-target-file (params filename)
  "Return final image filename for PARAMS, renaming FILENAME when needed."
  (if-let* ((target (cdr (assq :file params))))
      (progn
        (unless (string-equal (expand-file-name filename)
                              (expand-file-name target))
          (rename-file filename target t))
        target)
    filename))

(defun slime-py--org-babel-python-execute (oldfun body params)
  "Call OLDFUN with BODY and PARAMS using Swank for :slime blocks."
  (unless (slime-connected-p)
    (user-error "SLIME is not connected"))
  (let ((module (or (cdr (assq :module params))
                    (slime-lisp-package))))
    (slime-py--org-babel-python-send-string module org-babel-python--def-format-value)
    (slime-py--org-babel-python-send-string module slime-py--org-format-value t)
    (cl-letf (((symbol-function 'org-babel-python-initiate-session)
               (lambda (&rest _args) "slime"))
              ((symbol-function 'org-babel-comint-use-async)
               (lambda (_params) nil))
              ((symbol-function 'org-babel-python-send-string)
               (lambda (_session code)
                 (slime-py--org-babel-python-send-string module code))))
      (let ((result (funcall oldfun body params)))
        (if-let* ((filename (slime-py--org-image-result-file result)))
            (let ((target (slime-py--org-image-target-file params filename)))
              (slime-py--org-mark-result-as-image-file params target)
              target)
          result)))))

(defun slime-py--org-babel-execute-python (oldfun body params)
  "Run Org Babel Python BODY with Swank when PARAMS has :slime.
Call OLDFUN otherwise."
  (if (assq :slime params)
      (slime-py--org-babel-python-execute oldfun body params)
    (funcall oldfun body params)))

(advice-add 'org-babel-execute:python :around 'slime-py--org-babel-execute-python)

(provide 'slime-py-org)
;;; slime-py-org.el ends here
