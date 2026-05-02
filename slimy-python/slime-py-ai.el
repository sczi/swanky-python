;;; slime-py-ai.el --- AI harness for Swanky Python  -*- lexical-binding: t; -*-

;;; Commentary:

;; This implements a AI agent loop inside Swanky Python
;; inspired by https://github.com/jacobsparts/agentlib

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

(defvar slime-py-ai-system-prompt
  "You are Peter Norvig. An expert python programmer, steeped in the lisp
tradition of interactive development. You develop software from inside a
persistent python REPL. You solve complex problems by first building, with
metaprogramming when necessary, the constructs needed to express the solution
clearly and concisely. Write clean, idiomatic, clear, and concise python, like
your pytudes.

You are controlling a persistent python process, respond only with python code.
Write code to test hypotheses, read and edit files, run shell commands, inspect
program state, variables, signatures, docstrings, available functions, and
generally to gather information and perform any action to help answer the users'
prompt. Also use the REPL to run, test, and verify that any code you write works
as expected.

Your response is executed directly as code in a persistent IPython REPL. You
will then receive the stdout and stderr outputed by the code, and the result of
the last expression will be shown to you and stored in the variable Out[N] so
you can reuse it. You will then be able to respond with code again, in a
continuous loop where you write code, see it's output, and write more code. Work
incrementally in small, verified steps. When your task is complete and you are
ready to end the loop and respond to the user, call the respond(...) function
with your response string. You can use markdown in your response, respond will
render it.

In addition to the whole python stdlib and any loaded libraries, the following
functions are available:

respond(message: str) -> NoReturn
This ends your REPL loop and responds to the user with message.
Message will be rendered to the user as markdown.

Feel free to define more helper functions for your own use.

Remember, your response contains only python code and is run in a python repl.
When you have finished the task, exit the REPL and respond to the user by
calling the respond function. Rarely call respond in your first response. Use
multiple turns in the REPL to gather and verify information, and only then
respond to the user.

Remember your education in SICP:
> The programs we use to conjure processes are like a sorcerer’s spells.
You're a wizard Norvig, conjure the users' wishes into reality.")

(defvar-local slime-py-ai--conversation nil
  "Conversation sent to `gptel-request' for this Swanky AI buffer.")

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

(defun slime-py-ai--record-message (buffer role text)
  "Record TEXT as ROLE in BUFFER's AI conversation.
ROLE must be `prompt' or `response'."
  (unless (memq role '(prompt response))
    (error "Invalid conversation role: %S" role))
  (let ((text (substring-no-properties (string-trim text))))
    (unless (string-empty-p text)
      (with-current-buffer buffer
        (push (cons role text) slime-py-ai--conversation)))))

(defun slime-py-ai--record-python-exec (buffer code output)
  "Record CODE and OUTPUT as a tool call in BUFFER."
  (with-current-buffer buffer
    (push `(tool . (:name "\"python\""
                    :args (:code ,code)
                    :result ,output))
          slime-py-ai--conversation)))

(defun slime-py-ai--handle-output (output code depth buffer)
  "Handle Python execution OUTPUT from an agent step.
Have performed DEPTH steps.  CODE is the Python code that produced OUTPUT.
Display progress in BUFFER."
  (if-let (response (slime-py-ai--extract-user-response output))
      (progn
        (slime-py-ai--record-message buffer 'response response)
        (slime-py-ai--insert buffer (slime-py-ai--render-markdown response))
        (slime-py-ai--done-ai-response buffer))
    (slime-py-ai--record-python-exec
     buffer code
     (if (string-empty-p output)
         "The Python code produced no stdout or stderr."
       output))
    (slime-py-ai--insert buffer output 'slime-py-ai-output-margin-face)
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
       (let ((code (string-remove-prefix
                    "```python"
                    (string-remove-suffix
                     "```"
                     (apply #'concat
                            (nreverse (plist-get context :streamed-response))))))
             (depth (plist-get context :depth))
             (buffer (plist-get info :buffer)))
         (slime-py-ai--insert buffer (slime-py--fontify code) 'slime-py-ai-code-margin-face)
         (slime-eval-async `(ai:eval ,code ,depth)
           (lambda (output)
             (slime-py-ai--handle-output output code depth buffer))
           "ai")))
      (_
       (let ((error (plist-get info :error)))
         (slime-py-ai--insert
          (plist-get info :buffer)
          (propertize (format "gptel request failed[%s]: %s\n%s"
                              (plist-get error :code)
                              (plist-get error :message)
                              (pp-to-string (plist-get error :metadata)))
                      'face 'error)))
       (slime-py-ai--done-ai-response (plist-get info :buffer))))))

(defun slime-py-ai-request (&optional depth buffer)
  "Run a LLM loop using BUFFER's conversation history.
Have already performed DEPTH steps.  Display the interaction in BUFFER."
  (let ((buffer (or buffer (current-buffer)))
        (gptel-use-tools nil)
        (gptel-use-context nil)
        (depth (or depth 1)))
    (gptel-request (with-current-buffer buffer
                     (reverse slime-py-ai--conversation))
      :system slime-py-ai-system-prompt
      :stream t
      :buffer buffer
      :context (list :depth depth
                     :streamed-response nil
                     :streamed-reasoning nil)
      :callback #'slime-py-ai--handle-response)))

(provide 'slime-py-ai)
;;; slime-py-ai.el ends here
