;;; slime-py-ai.el --- AI harness for Swanky Python  -*- lexical-binding: t; -*-

;;; Commentary:

;; This implements a CodeAct style AI harness inside Swanky Python

;;; Code:

(require 'gptel)
(require 'slime)

(defconst slime-py-ai-user-response-id "8cc8f4f9-614e-481d-a69c-74e52d583e1a")
(defconst slime-py-ai-user-response-start
  (concat "user-response-start-" slime-py-ai-user-response-id))
(defconst slime-py-ai-user-response-end
  (concat "user-response-end-" slime-py-ai-user-response-id))
(defconst slime-py-ai-max-recursion-depth 10)

(defvar slime-py-ai-code-act-system-prompt
  "You are controlling a live Python process through Swanky Python.
Respond only with Python code. Do not wrap code in Markdown.
The code runs in the swanky_python.ai module.
When you are ready to answer the user, call respond with the response string.")

(defun slime-py-ai--extract-user-response (output)
  "Return the marker-wrapped user response from OUTPUT, or nil."
  (when-let* ((start-pos (string-search slime-py-ai-user-response-start output))
              (content-start (+ start-pos (length slime-py-ai-user-response-start)))
              (end-pos (string-search slime-py-ai-user-response-end output content-start)))
    (substring output content-start end-pos)))

(defun slime-py-ai--handle-output (output depth)
  "Handle Python execution OUTPUT from a CodeAct step.
Have performed DEPTH steps."
  (if-let* ((response (slime-py-ai--extract-user-response output)))
      (message "AI Returned: %s" response)
    (if (>= depth slime-py-ai-max-recursion-depth)
        (message "AI recursion limit reached after %d steps" depth)
      (slime-py-ai-request
       (if (string-empty-p output)
           "The Python code produced no stdout or stderr. Continue."
         output)
       (1+ depth)))))


(defun slime-py-ai--handle-response (response info)
  "Run the LLM RESPONSE as Python code, or report an error from INFO."
  (let ((context (plist-get info :context)))
    (cond
     ((stringp response)
      (push response (plist-get context :streamed-response)))
     ((eq response t)
      (let ((code (apply #'concat
                         (nreverse (plist-get context :streamed-response))))
            (depth (plist-get context :depth)))
        (slime-eval-async `(ai:eval ,code)
          (lambda (output)
            (slime-py-ai--handle-output output depth))
          "ai")))
     (t
      (message "gptel request failed: %S" info)))))

(defun slime-py-ai-request (prompt &optional depth)
  "Run a LLM loop starting with PROMPT.
Have already performed DEPTH steps."
  (interactive "sPrompt: ")
  (let ((gptel-use-tools nil)
        (gptel-use-context nil)
        (depth (or depth 1)))
    (gptel-request prompt
      :system slime-py-ai-code-act-system-prompt
      :stream t
      :context (list :depth depth
                     :streamed-response nil)
      :callback #'slime-py-ai--handle-response)))

(provide 'slime-py-ai)
;;; slime-py-ai.el ends here
