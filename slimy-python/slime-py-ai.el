;;; slime-py-ai.el --- AI harness for Swanky Python  -*- lexical-binding: t; -*-

;;; Commentary:

;; This implements a AI agent loop inside Swanky Python

;;; Code:

(require 'gptel)
(require 'markdown-mode)
(require 'slime)
(require 'slime-presentations)
(require 'slime-py-ai-ui)
(require 'slime-py-common)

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

You are operating in a turn-based REPL protocol, respond only with python code.
Write code to test hypotheses, read and edit files, run shell commands, inspect
program state, variables, signatures, docstrings, available functions, and
generally to gather information and perform any action to help answer the users'
prompt. Also use the REPL to run, test, and verify that any code you write works
as expected.

Your response is executed directly as a code cell in a persistent IPython REPL.
You will then receive the stdout and stderr outputed by the code, and the result
of the last expression will be shown to you and stored in the variable Out[N] so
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

Remember, you are operating in a turn-based REPL protocol.

Each assistant response is executed as exactly one IPython cell. After you output code, you must stop. You will receive the stdout, stderr, traceback, and updated Out[N] result in the next turn.

Work in small cells. A normal investigative step should contain only one of:
- a definition,
- a single expression to evaluate,
- a small print/inspection,
- a small test,
- or a final respond(...).

Only call respond(...) when you have already observed enough results from previous REPL turns to answer confidently.

Remember your education in SICP:
> The programs we use to conjure processes are like a sorcerer’s spells.
You're a wizard Norvig, conjure the users' wishes into reality.")

(defvar-local slime-py-ai--conversation nil
  "Conversation sent to `gptel-request' for this Swanky AI buffer.")

(defvar-local slime-py-ai--session-cell-number 0
  "Current cell number in IPython REPL.")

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

(defun slime-py-ai--record-reasoning (buffer info)
  "Record raw reasoning replay items from INFO in BUFFER's AI conversation."
  (when-let* ((items (plist-get info :openai-responses-reasoning-items)))
    (with-current-buffer buffer
      (push (cons 'reasoning items) slime-py-ai--conversation))))

(defun slime-py-ai--xml-section (tag text)
  "Return an XML section named TAG containing TEXT, or nil."
  (when (and (stringp text) (not (string-empty-p text)))
    (format "<%s>\n%s\n</%s>\n" tag text tag)))

(defun slime-py-ai--repl-observation-xml (output)
  "Return XML observation for Python execution OUTPUT."
  (let-alist output
    (concat
     "<repl_observation>\n"
     "This is the result of executing your previous raw Python cell.\n"
     "It is not a user message.\n"
     "Continue by outputting exactly one raw Python cell.\n"
     (slime-py-ai--xml-section "stdout" .:stdout)
     (slime-py-ai--xml-section "stderr" .:stderr)
     (slime-py-ai--xml-section "traceback" .:tb_string)
     (slime-py-ai--xml-section "syntax_error" .:syntax_error)
     .:result
     "</repl_observation>")))

(defun slime-py-ai--insert-output (buffer output)
  "Insert structured Python OUTPUT into BUFFER."
  (let-alist output
    (slime-py-ai--insert buffer .:stdout 'slime-py-ai-output-margin-face)
    (slime-py-ai--insert buffer .:stderr 'slime-py-ai-error-output-margin-face)
    (slime-py-ai--insert buffer .:tb_string 'slime-py-ai-error-output-margin-face)
    (slime-py-ai--insert buffer .:syntax_error 'slime-py-ai-error-output-margin-face)
    (slime-py-ai--insert-result buffer output)))

(defun slime-py-ai--insert-result (buffer output)
  "Insert Python result from OUTPUT into BUFFER as a presentation."
  (let-alist output
    (when .:result_repr
      (with-current-buffer buffer
        (let ((start (slime-py-ai--process-position))
              (proc (slime-py-ai--process)))
          (goto-char start)
          (insert (format "Out[%d]: " .:result_prompt_n))
          (slime-insert-presentation .:result_repr .:result_presentation_id)
          (set-marker (process-mark proc) (point))
          (slime-py-ai--add-margin start (point) 'slime-py-ai-output-margin-face)
          (slime-py-ai--output "\n\n"))))))

(defun slime-py-ai--handle-output (output depth buffer)
  "Handle Python execution OUTPUT from an agent step.
Have performed DEPTH steps. Display progress in BUFFER."
  (let* ((python-output (slime-py-ai--repl-observation-xml output))
         (response (alist-get :response output)))
    (slime-py-ai--record-message buffer 'prompt python-output)
    (slime-py-ai--insert-output buffer output)
    (if response
        (progn
          (slime-py-ai--record-message buffer 'response response)
          (slime-py-ai--insert buffer (slime-py-ai--render-markdown response))
          (slime-py-ai--done-ai-response buffer))
      (if (>= depth slime-py-ai-max-recursion-depth)
          (progn
            (slime-py-ai--insert
             buffer
             (propertize (format "AI recursion limit reached after %d steps" depth)
                         'face 'error))
            (slime-py-ai--done-ai-response buffer))
        (slime-py-ai-request (1+ depth) buffer)))))

(defun slime-py-ai--handle-response (response info)
  "Run the LLM RESPONSE as Python code, or report an error from INFO."
  (let ((context (plist-get info :context))
        (buffer (plist-get info :buffer)))
    (pcase response
      ((pred stringp)
       (push response (plist-get context :streamed-response)))
      (`(reasoning . ,(and reasoning (pred stringp)))
       (push reasoning (plist-get context :streamed-reasoning)))
      ('(reasoning . t)
       (let ((reasoning (apply #'concat
                               (nreverse (plist-get context :streamed-reasoning)))))
         (slime-py-ai--insert buffer reasoning 'slime-py-ai-reasoning-margin-face)))
      ('t
       (let ((code (string-remove-prefix
                    "```python"
                    (string-remove-suffix
                     "```"
                     (apply #'concat
                            (nreverse (plist-get context :streamed-response))))))
             (depth (plist-get context :depth)))
         (slime-py-ai--record-reasoning buffer info)
         (slime-py-ai--record-message buffer 'response code)
         (slime-py-ai--insert buffer (slime-py--fontify code) 'slime-py-ai-code-margin-face)
         (with-current-buffer buffer
           (slime-eval-async `(ai:eval ,code ,slime-py-ai--session-id)
             (lambda (output)
               (slime-py-ai--handle-output output depth buffer))
             "ai")
           (cl-incf slime-py-ai--session-cell-number))))
      ('abort
       (slime-py-ai--insert
        buffer
        (propertize "request aborted"
                    'face 'error))
       (slime-py-ai--done-ai-response buffer))
      (_
       (let ((error (plist-get info :error)))
         (slime-py-ai--insert
          buffer
          (propertize (format "gptel request failed[%s]: %s\n%s"
                              (plist-get error :code)
                              (plist-get error :message)
                              (pp-to-string (plist-get error :metadata)))
                      'face 'error)))
       (slime-py-ai--done-ai-response buffer)))))

(defun slime-py-ai-request (&optional depth buffer)
  "Run a LLM loop using BUFFER's conversation history.
Have already performed DEPTH steps.  Display the interaction in BUFFER."
  (let ((buffer (or buffer (current-buffer)))
        (gptel-use-tools nil)
        (gptel-use-context nil)
        (depth (or depth 1)))
    (with-current-buffer buffer
      (push (cons 'prompt
                  (format "\nIn [%d]: " slime-py-ai--session-cell-number))
            slime-py-ai--conversation)
      (gptel-request (reverse slime-py-ai--conversation)
        :system slime-py-ai-system-prompt
        :stream t
        :buffer buffer
        :context (list :depth depth
                       :streamed-response nil
                       :streamed-reasoning nil)
        :callback #'slime-py-ai--handle-response))))

(provide 'slime-py-ai)
;;; slime-py-ai.el ends here
