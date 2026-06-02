;;; slime-py-org.el --- ob-python integration  -*- lexical-binding: t; -*-

;; Copyright (C) 2026  Scott Zimmermann

;; Author: Scott Zimmermann <sczi@disroot.org>
;; Keywords: internal

;;; Commentary:

;; Integration with org babel

;; Currently this is a horrible hack dependent on ob-python internals that could
;; break at any moment:
;;
;; 1. We're dynamically rebinding org-babel-python-send-string among other internal
;; ob-python functions to make it send to slime if :slime is present in params
;; 2. We mutate result-params in place so it shows result as an image if python
;; can convert the result to an image
;;
;; Probably I'll leave it like this until something breaks, at which point I'll
;; reimplement properly as a separate org babel backend. Then we can implement
;; image and rich results as emacs-jupyter does.
;;
;; The advantage of implementing it by advising ob-python internals was we don't
;; have to reimplement handling conversions of panda dataframes to org babel
;; tables, and a bunch of other such things ob-python implements.

;;; Code:

(require 'cl-lib)
(require 'ob-python)
(require 'org)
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
  "If result is an image, return __slime_py_org_image__:type:base64-data.")

(defun slime-py--org-babel-python-send-string (module body)
  "Evaluate Python BODY in MODULE with Swank and return its output."
  (let ((slime-current-thread 'org))
    (cl-destructuring-bind (output _value)
        (slime-eval `(swank:eval-and-grab-output ,body) module)
      output)))

(defun slime-py--org-babel-python-send-string-async (module body callback)
  "Evaluate Python BODY in MODULE with Swank, then call CALLBACK with output."
  (let ((slime-current-thread 'org))
    (slime-eval-async `(swank:eval-and-grab-output ,body)
      (lambda (result)
        (cl-destructuring-bind (output _value) result
          (when callback
            (funcall callback output))))
      module)))

(defun slime-py--org-image-result (result)
  "Return image data encoded in RESULT as (TYPE . DATA), or nil.
DATA is a base64-encoded string."
  (when (and (stringp result)
             (string-prefix-p slime-py--org-image-result-prefix result))
    (let ((payload (substring result (length slime-py--org-image-result-prefix))))
      (when (string-match "\\`\\([^:]+\\):\\(.*\\)\\'" payload)
        (cons (match-string 1 payload)
              (match-string 2 payload))))))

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

(defun slime-py--org-set-session-param (params session)
  "Set PARAMS' :session value to SESSION in place."
  (if-let* ((session-param (assq :session params)))
      (setcdr session-param session)
    (nconc params (list (cons :session session)))))

(defun slime-py--org-mark-result-as-image-file (params filename)
  "Mutate PARAMS so Org will insert FILENAME as a graphics file result."
  (slime-py--org-add-result-param params "file")
  (slime-py--org-add-result-param params "graphics")
  (slime-py--org-set-file-param params filename))

(defun slime-py--org-handle-image-result (result params)
  "If RESULT encodes image data, write it, update PARAMS, and return filename.
Return RESULT unchanged otherwise."
  (if-let* ((image (slime-py--org-image-result result)))
      (let ((filename (slime-py--org-write-image-result image params)))
        (slime-py--org-mark-result-as-image-file params filename)
        filename)
    result))

(defun slime-py--org-image-target-file (params type)
  "Return final image filename for PARAMS and image TYPE."
  (or (cdr (assq :file params))
      (org-babel-temp-file "slime-py-org-image-" (concat "." type))))

(defun slime-py--org-write-image-result (image params)
  "Write IMAGE to a file according to PARAMS and return the filename."
  (let* ((type (car image))
         (filename (slime-py--org-image-target-file params type))
         (data (base64-decode-string (cdr image))))
    (make-directory (file-name-directory (expand-file-name filename)) t)
    (with-temp-buffer
      (set-buffer-multibyte nil)
      (insert data)
      (write-region (point-min) (point-max) filename nil 'silent))
    filename))

(defun slime-py--org-babel-async-insert-result (buffer placeholder directory result-fn)
  "Replace async Org Babel PLACEHOLDER in BUFFER with RESULT-FN's result."
  (when (buffer-live-p buffer)
    (with-current-buffer buffer
      (save-excursion
        (save-restriction
          (widen)
          (goto-char (point-min))
          (when (search-forward placeholder nil t)
            (org-babel-previous-src-block)
            (let* ((info (org-babel-get-src-block-info))
                   (params (nth 2 info))
                   (default-directory directory)
                   (result (funcall result-fn params)))
              (org-babel-insert-result
               result
               (cdr (assq :result-params params))
               info)
              (when (member "graphics" (cdr (assq :result-params params)))
                (org-display-inline-images)))))))))

(defun slime-py--org-format-async-output-result (output params)
  "Format async OUTPUT according to PARAMS."
  (let ((result-params (cdr (assq :result-params params))))
    (org-babel-result-cond result-params
      output
      (org-babel-python-table-or-string output))))

(defun slime-py--org-format-async-value-result (results-file params)
  "Read RESULTS-FILE and format it according to PARAMS."
  (let ((result (org-babel-eval-read-file results-file)))
    (if (slime-py--org-image-result result)
        (slime-py--org-handle-image-result result params)
      (let ((result-params (cdr (assq :result-params params))))
        (org-babel-result-cond result-params
          result
          (org-babel-python-table-or-string result))))))

(defun slime-py--org-babel-python-async-evaluate-session
    (module body result-type result-params graphics-file)
  "Asynchronously evaluate Org Babel Python BODY in MODULE with Swank."
  (let* ((buffer (current-buffer))
         (directory default-directory)
         (tmp-src-file (org-babel-temp-file "python-")))
    (with-temp-file tmp-src-file
      (insert (if (and graphics-file (eq result-type 'output))
                  (format org-babel-python--output-graphics-wrapper
                          body graphics-file)
                body)))
    (pcase result-type
      (`output
       (let ((placeholder (org-id-uuid))
             (code (format "\
with open('%s') as __org_babel_python_tmpfile:
    exec(compile(__org_babel_python_tmpfile.read(), __org_babel_python_tmpfile.name, 'exec'))"
                           (org-babel-process-file-name tmp-src-file 'noquote))))
         (slime-py--org-babel-python-send-string-async
          module code
          (lambda (output)
            (slime-py--org-babel-async-insert-result
             buffer placeholder directory
             (lambda (params)
               (slime-py--org-format-async-output-result output params)))))
         placeholder))
      (`value
       (let ((results-file (or graphics-file
                               (org-babel-temp-file "python-"))))
         (slime-py--org-babel-python-send-string-async
          module
          (org-babel-python-format-session-value
           tmp-src-file results-file result-params)
          (unless graphics-file
            (lambda (_output)
              (slime-py--org-babel-async-insert-result
               buffer results-file directory
               (lambda (params)
                 (slime-py--org-format-async-value-result results-file params))))))
         results-file)))))

(defun slime-py--org-babel-python-execute (oldfun body params)
  "Call OLDFUN with BODY and PARAMS using Swank for :slime blocks."
  (unless (slime-connected-p)
    (user-error "SLIME is not connected"))
  (let ((module (or (cdr (assq :module params))
                    (slime-lisp-package))))
    (slime-py--org-set-session-param params "slime")
    (slime-py--org-babel-python-send-string module org-babel-python--def-format-value)
    (slime-py--org-babel-python-send-string module slime-py--org-format-value)
    (cl-letf (((symbol-function 'org-babel-python-initiate-session)
               (lambda (&rest _args) "slime"))
              ((symbol-function 'org-babel-python-async-evaluate-session)
               (lambda (_session code &optional result-type result-params graphics-file)
                 (slime-py--org-babel-python-async-evaluate-session
                  module code result-type result-params graphics-file)))
              ((symbol-function 'org-babel-python-send-string)
               (lambda (_session code)
                 (slime-py--org-babel-python-send-string module code))))
      (let ((result (funcall oldfun body params)))
        (slime-py--org-handle-image-result result params)))))

(defun slime-py--org-babel-execute-python (oldfun body params)
  "Run Org Babel Python BODY with Swank when PARAMS has :slime.
Call OLDFUN otherwise."
  (if (assq :slime params)
      (slime-py--org-babel-python-execute oldfun body params)
    (funcall oldfun body params)))

(advice-add 'org-babel-execute:python :around 'slime-py--org-babel-execute-python)

(defun slime-py--org-prepare-imported-python-blocks (file)
  "Normalize Python source blocks in FILE for Swank Org Babel execution."
  (with-current-buffer (find-file-noselect file)
    (org-mode)
    (org-babel-map-src-blocks nil
      (when (member lang '("python" "jupyter-python"))
        (save-excursion
          (when (string= lang "jupyter-python")
            (goto-char beg-lang)
            (delete-region beg-lang end-lang)
            (insert "python"))
          (goto-char beg-block)
          (let ((first-line (buffer-substring-no-properties
                             (line-beginning-position)
                             (line-end-position))))
            (unless (string-match-p (rx (or line-start blank) ":slime" (or line-end blank))
                                    first-line)
              (goto-char (line-end-position))
              (insert " :slime"))))))
    (save-buffer)))

(defun slime-py-org-import-ipynb (input-file output-file)
  "Convert INPUT-FILE notebook to OUTPUT-FILE Org using pandoc.
Then add :slime to Python source block headers."
  (interactive
   (let* ((current-ipynb (and buffer-file-name
                              (string-match-p (rx ".ipynb" string-end) buffer-file-name)
                              buffer-file-name))
          (input-file (read-file-name "Notebook file: "
                                      nil
                                      current-ipynb
                                      t
                                      (when current-ipynb
                                        (file-name-nondirectory current-ipynb))
                                      (lambda (file)
                                        (or (file-directory-p file)
                                            (string-match-p (rx ".ipynb" string-end) file)))))
          (default-output-file (concat (file-name-sans-extension input-file) ".org")))
     (list input-file
           (read-file-name "Output Org file: "
                           (file-name-directory input-file)
                           default-output-file
                           nil
                           (when default-output-file
                             (file-name-nondirectory default-output-file))))))
  (unless (executable-find "pandoc")
    (user-error "Could not find pandoc in PATH"))
  (let* ((error-buffer (get-buffer-create "*slime-py pandoc*"))
         (status (process-file "pandoc" nil error-buffer nil
                               "-f" "ipynb"
                               "-t" "org"
                               "-o" output-file
                               input-file)))
    (unless (eq status 0)
      (user-error "Pandoc failed with exit code %s (see %s)"
                  status
                  (buffer-name error-buffer))))
  (slime-py--org-prepare-imported-python-blocks output-file)
  (find-file output-file))

(provide 'slime-py-org)
;;; slime-py-org.el ends here
