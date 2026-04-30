;;; slime-py-ai.el --- AI harness for Swanky Python  -*- lexical-binding: t; -*-

;;; Commentary:

;; This implements a CodeAct style AI harness inside Swanky Python

;;; Code:

(require 'gptel)
(require 'markdown-mode)
(require 'slime)
(require 'slime-py-ai-ui)
(require 'slime-py-common)

(defconst slime-py-ai-user-response-id "8cc8f4f9-614e-481d-a69c-74e52d583e1a")
(defconst slime-py-ai-user-response-start
  (concat "user-response-start-" slime-py-ai-user-response-id))
(defconst slime-py-ai-user-response-end
  (concat "user-response-end-" slime-py-ai-user-response-id))
(defconst slime-py-ai-max-recursion-depth 10)

(defgroup slime-py-ai nil
  "AI support for Swanky Python."
  :group 'tools)

(defcustom slime-py-ai-small-model nil
  "Model used for lightweight AI requests.
When nil, use `gptel-model'."
  :type 'sexp
  :group 'slime-py-ai)

(defvar slime-py-ai-code-act-system-prompt
  "You are controlling a live Python process through Swanky Python.
Respond only with Python code. Do not wrap code in Markdown.
The code runs in the swanky_python.ai module.
When you are ready to answer the user, call respond with the response string,
which can use markdown.")

(defun slime-py-ai--extract-user-response (output)
  "Return the marker-wrapped user response from OUTPUT, or nil."
  (when-let* ((start-pos (string-search slime-py-ai-user-response-start output))
              (content-start (+ start-pos (length slime-py-ai-user-response-start)))
              (end-pos (string-search slime-py-ai-user-response-end output content-start)))
    (substring output content-start end-pos)))

(defun slime-py-ai--done-ai-response (buffer)
  "Mark AI as done and show prompt in BUFFER."
  (with-current-buffer buffer
    (setq slime-py-ai--busy nil)
    (slime-py-ai--show-prompt)))

(defun slime-py-ai--simple-request (prompt callback &optional system)
  "Submit PROMPT to the LLM and call CALLBACK with the full response.
When SYSTEM is non-nil, use it as the system prompt.  Stream the
response internally and accumulate it before calling CALLBACK."
  (let ((chunks nil)
        (gptel-model (or slime-py-ai-small-model gptel-model)))
    (gptel-request prompt
      :system system
      :stream t
      :callback (lambda (response _info)
                  (pcase response
                    ((pred stringp)
                     (push response chunks))
                    ('t
                     (funcall callback (apply #'concat (nreverse chunks)))))))))

(defun slime-py-ai--clean-title (title)
  "Return TITLE trimmed for use in a Swanky AI buffer name."
  (let ((title (replace-regexp-in-string "[[:space:]\n]+" " "
                                         (string-trim title))))
    (string-trim title "[\"'` ]+" "[\"'` ]+")))

(defun slime-py-ai--render-markdown (string)
  "Render STRING in `gfm-view-mode'."
  (with-temp-buffer
    (insert string)
    (delay-mode-hooks (gfm-view-mode))
    (font-lock-ensure)
    (buffer-string)))

(defun slime-py-ai-title-after-first-prompt (buffer prompt)
  "Title BUFFER by asking the LLM for a title based on PROMPT."
  (slime-py-ai--simple-request
   (format "Generate a title for this conversation:\n%s" prompt)
   (lambda (title)
     (when (buffer-live-p buffer)
       (let ((title (slime-py-ai--clean-title title)))
         (unless (string-empty-p title)
           (with-current-buffer buffer
             (rename-buffer (format "*Swanky AI: %s*" title) t))))))
   "Respond only with a concise title. Do not use quotation marks."))

(defun slime-py-ai--handle-output (output depth buffer)
  "Handle Python execution OUTPUT from a CodeAct step.
Have performed DEPTH steps.  Display progress in BUFFER."
  (if-let (response (slime-py-ai--extract-user-response output))
      (progn
        (slime-py-ai--record-message buffer 'assistant response)
        (slime-py-ai--insert buffer (slime-py-ai--render-markdown response))
        (slime-py-ai--done-ai-response buffer))
    (slime-py-ai--insert buffer output 'slime-py-ai-output-margin-face)
    (slime-py-ai--record-message
     buffer 'user
     (if (string-empty-p output)
         "The Python code produced no stdout or stderr. Continue."
       output))
    (if (>= depth slime-py-ai-max-recursion-depth)
        (progn
          (slime-py-ai--insert
           buffer
           (propertize (format "AI recursion limit reached after %d steps" depth)
                       'face 'error))
          (slime-py-ai--done-ai-response buffer))
      (slime-py-ai-request (1+ depth) buffer))))


(defun slime-py-ai--handle-response (response info)
  "Run the LLM RESPONSE as Python code, or report an error from INFO."
  (let ((context (plist-get info :context)))
    (pcase response
      ((pred stringp)
       (push response (plist-get context :streamed-response)))
      (`(reasoning . ,(and reasoning (pred stringp)))
       (push reasoning (plist-get context :streamed-reasoning)))
      ('(reasoning . t)
       (let ((reasoning (apply #'concat
                               (nreverse (plist-get context :streamed-reasoning))))
             (buffer (plist-get info :buffer)))
         (slime-py-ai--insert buffer reasoning 'slime-py-ai-reasoning-margin-face)))
      ('t
       (let ((code (apply #'concat
                          (nreverse (plist-get context :streamed-response))))
             (depth (plist-get context :depth))
             (buffer (plist-get info :buffer)))
         (slime-py-ai--record-message buffer 'assistant code)
         (slime-py-ai--insert buffer (slime-py--fontify code) 'slime-py-ai-code-margin-face)
         (slime-eval-async `(ai:eval ,code)
           (lambda (output)
             (slime-py-ai--handle-output output depth buffer))
           "ai")))
      (_
       (slime-py-ai--insert
        (plist-get info :buffer)
        (propertize (format "gptel request failed\nresponse: %S\ninfo: %s\n"
                            response info)
                    'face 'error))
       (slime-py-ai--done-ai-response (plist-get info :buffer))))))

(defun slime-py-ai-request (&optional depth buffer)
  "Run a LLM loop using BUFFER's conversation history.
Have already performed DEPTH steps.  Display the interaction in BUFFER."
  (let ((buffer (or buffer (current-buffer)))
        (gptel-use-tools nil)
        (gptel-use-context nil)
        (depth (or depth 1)))
    (gptel-request (with-current-buffer buffer
                     slime-py-ai--conversation)
      :system slime-py-ai-code-act-system-prompt
      :stream t
      :buffer buffer
      :context (list :depth depth
                     :streamed-response nil
                     :streamed-reasoning nil)
      :callback #'slime-py-ai--handle-response)))

(provide 'slime-py-ai)
;;; slime-py-ai.el ends here
