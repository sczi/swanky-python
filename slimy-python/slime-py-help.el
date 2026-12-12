;;; slime-py-help.el --- slime-help for python -*- lexical-binding: t; -*-

;;; Commentary:

;; Python setup of slime-help, and rendering of the reStructuredText and
;; Sphinx markup in docstrings, with cross-references like :class:`Foo`
;; linking to their help pages.
;;
;; Docstrings are fontified by `rst-mode' in a hidden buffer, which knows
;; where reST inline markup may start and end, and then each fontified
;; construct is replaced by its rendering, without the markup.
;;
;; Math from :math: and .. math:: is displayed as images if opencode-latex
;; is available, otherwise as its TeX.

;;; Code:

(require 'rst)
(require 'slime)
(require 'slime-help)
(require 'slime-presentations)
(require 'text-property-search)

(setopt slime-help-parse-docstrings nil
        slime-help-package-format "This is a Python module with %d identifiers."
        slime-help-system-format "This is a Python package distribution with %d dependencies."
        slime-help-systems-buffer-name "*slime-help: registered Python package distributions*"
        slime-help-packages-buffer-name "*slime-help: Python modules*"
        slime-help-print-case 'identity
        slime-help-verbose t)

(defface slime-py-help-code
  '((t :inherit font-lock-constant-face))
  "Face for code in docstrings."
  :group 'slime-help-faces)

(defface slime-py-help-section
  '((t :inherit bold))
  "Face for section headings in docstrings."
  :group 'slime-help-faces)

;;;; Describing objects

(defun slime-py-help-symbol (name)
  "Open slime-help for NAME, the class of its value if it's a local variable.
So help on a variable holding a list opens the page of builtins.list."
  (interactive (list (slime-read-symbol-name "Describe symbol: ")))
  (if-let* ((full-name (slime-eval `(swank-help:help-full-name ,name))))
      (slime-help-symbol full-name)
    (message "No help found for %s" name)))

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

;;;; Cross-references

(defvar slime-py-help--context nil
  "(NAME . PACKAGE) of the help page being rendered.
Cross-references in its docstrings are resolved relative to NAME, which
may itself be relative to the python module PACKAGE.")

(defun slime-py-help--with-context (orig name &rest args)
  "Call ORIG with NAME and ARGS, rendering docstrings in the context of NAME."
  (let ((slime-py-help--context (cons name (slime-current-package))))
    (apply orig name args)))

(dolist (fn '(slime-help-class slime-help-function slime-help-variable slime-help-package))
  (advice-add fn :around #'slime-py-help--with-context))

(define-button-type 'slime-py-help-xref
  'action #'slime-py-help--follow-xref
  'follow-link t)

(defun slime-py-help--xref (label target)
  "Return LABEL as a button linking to the help page of TARGET."
  (slime-help--button label 'slime-py-help-xref
                      'slime-py-target target
                      'slime-py-context slime-py-help--context
                      'help-echo (format "Describe %s" target)))

(defun slime-py-help--follow-xref (button)
  "Open the help page of the target of BUTTON."
  (pcase-let* ((target (button-get button 'slime-py-target))
               (`(,context . ,package) (button-get button 'slime-py-context))
               (full-name (let ((slime-buffer-package package))
                            (slime-eval `(swank-help:resolve-doc-reference ,target ,context)))))
    (if full-name
        (slime-help-symbol full-name)
      (message "No help found for %s" target))))

;;;; Rendering reStructuredText

(defconst slime-py-help--python-roles
  '("class" "meth" "func" "mod" "attr" "exc" "data" "const" "obj" "type")
  "Sphinx roles that refer to python objects.")

(defconst slime-py-help--exception-fields '("raises" "raise" "except" "exception")
  "Field names whose argument is an exception.")

(defconst slime-py-help--role-regexp
  (rx ":" (? "py:") (group (+ (any alnum "_-"))) ":" (group "`" (+ (not "`")) "`"))
  "Regexp matching interpreted text with a role prefix, like :class:`Foo`.")

(defconst slime-py-help--google-section-regexp
  (rx bol (* blank)
      (group (or "Args" "Arguments" "Attributes" "Example" "Examples"
                 "Keyword Args" "Keyword Arguments" "Methods" "Note" "Notes"
                 "Other Parameters" "Parameters" "Raises" "References" "Return"
                 "Returns" "See Also" "Todo" "Warning" "Warnings" "Warns"
                 "Yield" "Yields")
             ":")
      (* blank) eol)
  "Regexp matching a Google style docstring section heading.")

(defvar slime-py-help--rst-buffer nil
  "Hidden buffer in which docstrings are fontified by `rst-mode'.")

(defun slime-py-help--rst-buffer ()
  "Return `slime-py-help--rst-buffer', creating it if needed."
  (unless (buffer-live-p slime-py-help--rst-buffer)
    (setq slime-py-help--rst-buffer (generate-new-buffer " *slime-py-help rst*" t))
    (with-current-buffer slime-py-help--rst-buffer
      (delay-mode-hooks (rst-mode))
      (font-lock-set-defaults)
      ;; docutils allows a space before the :: of a directive, as in torch's
      ;; ".. math ::", but rst-mode doesn't
      (font-lock-add-keywords
       nil `((,(rx bol (* blank) (group ".." (+ blank) (+ (any alnum "_.:+-"))
                                        " ::")
                   (or blank eol))
              1 'rst-directive)))))
  slime-py-help--rst-buffer)

(defun slime-py-help--rst-faces (&optional pos)
  "List of the faces `rst-mode' gave the text at POS."
  (ensure-list (get-text-property (or pos (point)) 'slime-py-rst)))

(defun slime-py-help--replace (beg end string)
  "Replace the text from BEG to END by STRING."
  (delete-region beg end)
  (goto-char beg)
  (insert string))

(defun slime-py-help--runs (pred fn)
  "Call FN with the bounds of each run of text whose rst faces satisfy PRED.
Runs are visited last first, so FN may edit the text of its run."
  (goto-char (point-max))
  (let (match)
    (while (setq match (text-property-search-backward
                        'slime-py-rst nil
                        (lambda (_ faces) (funcall pred (ensure-list faces)))))
      (let ((beg (prop-match-beginning match)))
        (funcall fn beg (prop-match-end match))
        (goto-char beg)))))

(defun slime-py-help--has (face)
  "Return a predicate for `slime-py-help--runs' matching runs with FACE."
  (lambda (faces) (memq face faces)))

(defun slime-py-help--title-p (faces)
  "Whether FACES include a section title face."
  (seq-some (lambda (face) (string-prefix-p "rst-level-" (symbol-name face))) faces))

(defun slime-py-help--unwrap (open close face)
  "Return a function replacing text between OPEN and CLOSE by its inside in FACE."
  (lambda (beg end)
    (let ((text (buffer-substring-no-properties beg end)))
      (when (and (string-prefix-p open text) (string-suffix-p close text)
                 (> (length text) (+ (length open) (length close))))
        (slime-py-help--replace
         beg end (propertize (substring text (length open) (- (length close))) 'face face))))))

(defun slime-py-help--literal (beg end)
  "Render the inline literal or literal block from BEG to END."
  (let ((text (buffer-substring-no-properties beg end)))
    (slime-py-help--replace
     beg end (propertize (if (string-match (rx bos "``" (group (+ anything)) "``" eos) text)
                             (match-string 1 text)
                           text)
                         'face 'slime-py-help-code))))

(defun slime-py-help--block (beg end)
  "Render the block markup from BEG to END, like :: or >>>."
  (pcase (buffer-substring-no-properties beg end)
    ((or ">>>" "...") (put-text-property beg end 'face 'slime-py-help-code))
    ;; "Example::" is shown as "Example:" while "Example ::" and a "::" on
    ;; its own line are removed
    ("::" (goto-char beg)
     (if (or (bolp) (memq (char-before) '(?\s ?\t)))
         (delete-region (progn (skip-chars-backward " \t") (point)) end)
       (slime-py-help--replace beg end ":")))))

(defun slime-py-help--role (role text)
  "Render the interpreted TEXT of ROLE, like the Path of :class:`~pathlib.Path`."
  (pcase-let ((`(,title ,target)
               (if (string-match (rx bos (group (*? anything)) (* space)
                                     "<" (group (+ (not ">"))) ">" eos)
                                 text)
                   (list (match-string 1 text) (match-string 2 text))
                 (list nil text))))
    (cond
     ((equal role "math")
      (propertize text 'face 'slime-py-help-code 'slime-py-math (cons text nil)))
     ((and (member role slime-py-help--python-roles) (string-prefix-p "!" target))
      (propertize (or title (substring target 1)) 'face 'slime-py-help-code))
     ((member role slime-py-help--python-roles)
      (slime-py-help--xref (or title
                               (if (string-prefix-p "~" target)
                                   (car (last (split-string (substring target 1) "\\.")))
                                 (string-remove-prefix "." target)))
                           target))
     ((and (member role '("pep" "rfc")) (string-match (rx bos (group (+ digit))
                                                          (? "#" (group (+ anything))))
                                                      target))
      (let* ((number (string-to-number (match-string 1 target)))
             (anchor (match-string 2 target))
             (url (if (equal role "pep")
                      (format "https://peps.python.org/pep-%04d/" number)
                    (format "https://datatracker.ietf.org/doc/html/rfc%d" number))))
        (slime-help--button (or title (format "%s %d" (upcase role) number))
                            'slime-help-link-button
                            'url (if anchor (concat url "#" anchor) url))))
     (t (propertize (or title target) 'face 'slime-help-keyword)))))

(defun slime-py-help--roles ()
  "Render all interpreted text with a role prefix, like :class:`Foo`."
  (goto-char (point-min))
  (while (re-search-forward slime-py-help--role-regexp nil t)
    (when (memq 'rst-external (slime-py-help--rst-faces (match-beginning 2)))
      (slime-py-help--replace (match-beginning 0) (match-end 0)
                              (slime-py-help--role (match-string-no-properties 1)
                                                   (substring (match-string-no-properties 2) 1 -1))))))

(defun slime-py-help--field (name args)
  "Render the field marker of field NAME with ARGS, like :param x:."
  (concat (propertize name 'face 'slime-help-keyword)
          (unless (string-empty-p args)
            (concat " " (if (member name slime-py-help--exception-fields)
                            (slime-py-help--xref args args)
                          (propertize args 'face 'slime-help-argument))))
          ":"))

(defun slime-py-help--external (beg end)
  "Render the interpreted text without a role or field marker from BEG to END."
  (let ((text (buffer-substring-no-properties beg end)))
    (cond
     ((string-match (rx bos "`" (group (+ anything)) "`" eos) text)
      (slime-py-help--replace beg end (propertize (match-string 1 text)
                                                  'face 'slime-py-help-code)))
     ((string-match (rx bos ":" (group (+ (not (any space ":"))))
                        (group (* anything)) ":" eos)
                    text)
      (slime-py-help--replace beg end (slime-py-help--field
                                       (match-string 1 text)
                                       (string-trim (match-string 2 text))))))))

(defconst slime-py-help--directive-titles
  '(("versionadded" . "Added in version")
    ("versionchanged" . "Changed in version")
    ("deprecated" . "Deprecated since version")
    ("versionremoved" . "Removed in version")
    ("seealso" . "See also"))
  "Titles of directives other than their capitalized names.")

(defconst slime-py-help--code-directives
  '("code" "code-block" "sourcecode" "doctest" "testcode" "testoutput")
  "Directives whose content is code.")

(defun slime-py-help--directive-content (beg end keep-arguments)
  "Replace the directive marker from BEG to END and its line by its content.
Return the bounds of its content, the following lines indented past the
marker, starting with the arguments after the marker if KEEP-ARGUMENTS.
The content is left out of the rendering of reST markup."
  (goto-char beg)
  (let ((column (current-column))
        (arguments (string-trim (buffer-substring-no-properties end (line-end-position)))))
    (if (and keep-arguments (not (string-empty-p arguments)))
        (progn (delete-region beg (line-end-position))
               (insert "   " arguments)
               (forward-line 0))
      (slime-py-help--delete-line beg end))
    (let ((content-end (or (save-excursion (rst-forward-indented-block (1+ column)))
                           (point-max))))
      (remove-list-of-text-properties (point) content-end '(slime-py-rst))
      (list (point) content-end))))

(defun slime-py-help--math-block (start end)
  "Mark each paragraph from START to END as an equation, of display math."
  (goto-char start)
  (while (re-search-forward (rx (not space)) end t)
    (let* ((beg (match-beginning 0))
           (next (if (re-search-forward (rx bol (* blank) eol) end t) (point) end))
           (equation-end (progn (goto-char next)
                                (skip-chars-backward " \t\n" beg)
                                (point)))
           (tex (mapconcat #'string-trim
                           (split-string (buffer-substring-no-properties beg equation-end) "\n")
                           "\n")))
      (add-text-properties beg equation-end
                           `(face slime-py-help-code slime-py-math ,(cons tex t)))
      (goto-char next))))

(defun slime-py-help--directive (beg end)
  "Render the directive marker from BEG to END, like .. note::."
  (let ((text (buffer-substring-no-properties beg end)))
    (when (string-match (rx bos ".." (+ blank) (group (+ (not (any ":" space)))) (? " ") "::" eos)
                        text)
      (let* ((name (match-string 1 text))
             (title (or (alist-get name slime-py-help--directive-titles nil nil #'equal)
                        (capitalize (string-replace "-" " " name)))))
        (cond
         ((member name slime-py-help--code-directives)
          ;; drop the arguments, like the language
          (pcase-let ((`(,start ,end) (slime-py-help--directive-content beg end nil)))
            (put-text-property start end 'face 'slime-py-help-code)))
         ((equal name "math")
          (apply #'slime-py-help--math-block (slime-py-help--directive-content beg end t)))
         (t
          (slime-py-help--replace beg end (propertize title 'face 'slime-py-help-section))
          (if (assoc name slime-py-help--directive-titles)
              ;; Deprecated since version 1.0: Use X.
              (unless (eolp) (end-of-line) (insert ":"))
            (insert ":"))))))))

(defun slime-py-help--directives ()
  "Render all directives, first to last.
A directive's content ends at the next line that isn't indented past it,
which may be another directive that must not have been rendered yet."
  (goto-char (point-min))
  (let (match)
    (while (setq match (text-property-search-forward
                        'slime-py-rst nil
                        (lambda (_ faces) (memq 'rst-directive (ensure-list faces)))))
      (let ((beg (prop-match-beginning match))
            (end (prop-match-end match)))
        (slime-py-help--directive beg end)
        ;; past it if it wasn't rendered, like a substitution definition
        (goto-char (if (memq 'rst-directive (slime-py-help--rst-faces beg)) end beg))))))

(defun slime-py-help--reference (beg end)
  "Render the hyperlink reference from BEG to END, like `title <url>`_."
  (let ((text (buffer-substring-no-properties beg end)))
    (cond
     ((string-match (rx bos "`" (group (*? anything)) (* space)
                        "<" (group (+ (not ">"))) ">`" (** 1 2 "_") eos)
                    text)
      (let ((title (match-string 1 text))
            (url (match-string 2 text)))
        (slime-py-help--replace
         beg end (if (string-match-p (rx bos (+ alpha) "://") url)
                     (slime-help--button (if (string-empty-p title) url title)
                                         'slime-help-link-button 'url url)
                   (if (string-empty-p title) url title)))))
     ((string-match (rx bos (? "`") (group (+? anything)) (? "`") (** 1 2 "_") eos) text)
      (slime-py-help--replace beg end (match-string 1 text))))))

(defun slime-py-help--delete-line (beg _end)
  "Delete the line containing BEG, like a section title's underline."
  (goto-char beg)
  (delete-region (line-beginning-position) (min (point-max) (1+ (line-end-position)))))

(defun slime-py-help--google-sections ()
  "Show Google style section headings like Args: as headings."
  (goto-char (point-min))
  (while (re-search-forward slime-py-help--google-section-regexp nil t)
    (unless (get-text-property (match-beginning 1) 'face)
      (put-text-property (match-beginning 1) (match-end 1) 'face 'slime-py-help-section))))

(defun slime-py-help-render-docstring (docstring)
  "Return DOCSTRING with its reStructuredText markup rendered."
  (with-current-buffer (slime-py-help--rst-buffer)
    (let ((inhibit-read-only t)
          (inhibit-modification-hooks t))
      (erase-buffer)
      (insert docstring)
      (font-lock-ensure)
      ;; move rst's faces out of the way, rendered text gets our own faces
      (let ((pos (point-min)))
        (while (< pos (point-max))
          (let ((next (next-single-property-change pos 'face nil (point-max))))
            (put-text-property pos next 'slime-py-rst (get-text-property pos 'face))
            (setq pos next))))
      (remove-list-of-text-properties (point-min) (point-max)
                                      '(face font-lock-multiline fontified))
      ;; literals first, so markup inside them is left alone
      (slime-py-help--runs (slime-py-help--has 'rst-literal) #'slime-py-help--literal)
      (slime-py-help--runs (slime-py-help--has 'rst-block) #'slime-py-help--block)
      ;; then directives, so the content of code and math ones is left alone
      (slime-py-help--directives)
      (slime-py-help--roles)
      (slime-py-help--runs (slime-py-help--has 'rst-external) #'slime-py-help--external)
      (slime-py-help--runs (slime-py-help--has 'rst-emphasis2)
                           (slime-py-help--unwrap "**" "**" 'bold))
      (slime-py-help--runs (slime-py-help--has 'rst-emphasis1)
                           (slime-py-help--unwrap "*" "*" 'italic))
      (slime-py-help--runs #'slime-py-help--title-p
                           (lambda (beg end)
                             (put-text-property beg end 'face 'slime-py-help-section)))
      (slime-py-help--runs (slime-py-help--has 'rst-adornment) #'slime-py-help--delete-line)
      (slime-py-help--runs (slime-py-help--has 'rst-reference) #'slime-py-help--reference)
      (slime-py-help--google-sections)
      (let ((rendered (buffer-string)))
        (remove-list-of-text-properties 0 (length rendered) '(slime-py-rst) rendered)
        ;; so the newlines slime-help inserts after it don't inherit them
        (put-text-property 0 (length rendered) 'rear-nonsticky t rendered)
        rendered))))

(defun slime-py-help--propertize-docstring (orig docstring)
  "Call ORIG with DOCSTRING after rendering its reStructuredText markup."
  (funcall orig (if (stringp docstring)
                    (slime-py-help-render-docstring docstring)
                  docstring)))

(declare-function opencode-latex-display "opencode-latex" (tex display-p start end))

(defun slime-py-help--display-math (buffer)
  "Display the math in help BUFFER as images, if opencode-latex is available."
  (when (require 'opencode-latex nil t)
    (with-current-buffer buffer
      (let ((pos (point-min)))
        (while (setq pos (text-property-not-all pos (point-max) 'slime-py-math nil))
          (let ((math (get-text-property pos 'slime-py-math))
                (next (next-single-property-change pos 'slime-py-math nil (point-max))))
            (opencode-latex-display (car math) (cdr math) pos next)
            (setq pos next)))))))

(advice-add 'slime-help--open-buffer :before #'slime-py-help--display-math)
(advice-add 'slime-help--propertize-docstring :around #'slime-py-help--propertize-docstring)
;; first lines of docstrings in the listings of modules and class methods
(advice-add 'slime-help--first-line :filter-return #'slime-help--propertize-docstring)

(defun slime-py-help--company-doc-buffer (name)
  "Return the slime-help buffer for completion candidate NAME."
  (save-window-excursion
    (slime-help-symbol (slime-eval `(completions:full-name-of-candidate ,name)))))

(with-eval-after-load 'slime-company
  (advice-add 'slime-company--doc-buffer :override #'slime-py-help--company-doc-buffer))

(provide 'slime-py-help)
;;; slime-py-help.el ends here
