(require hyrule [unless ->])
(require utils [when-let])
(import hyrule [rest flatten]
        utils [first last run!]
        threading [Thread]
        pprint [pprint]
        threading
        socket
        io
        os
        sys
        ast
        wat
        contextlib
        jedi)

(defmacro cl:progn [#* args]
  "alias for do"
  `(do ~@args))

;; print things how elisp reader wants them
(hy.repr-register list (fn [list] (+ "(" (.join " " (map hy.repr list)) ")")))
(hy.repr-register dict (fn [dict] (hy.repr (dict->plist dict))))
(hy.repr-register (type None) (fn [none] "nil"))
(hy.repr-register (type (.keys {})) (fn [dict-keys] (hy.repr (list dict-keys))))

(setv swank::*load-path* []
      nil None
      *module* "foo"
      *conn* None
      *presentations* [])

(defn cl:push [item list]
  "append ITEM to LIST."
  (list.append item))

(defn dict->plist [dict]
  "Convert python DICT to property list."
  (setv list [])
  (run! list.extend (dict.items))
  list)

(defn swank:connection-info []
  (setv uname (os.uname))
  {:pid (os.getpid)
   :style :spawn
   :encoding {:coding-systems ["utf-8-unix" "iso-latin-1-unix"]}
   :lisp-implementation {:type "PYTHON"
                         :name "python"
                         :version sys.version
                         :program sys.executable}
   :machine {:instance uname.nodename
             :type uname.machine
             :version uname.version}
   :modules (list (sys.modules.keys))
   :package {:name __name__
             :prompt ">>>"}
   :version "2.31.git"})

(defn swank:swank-require [#* contribs])
(defn swank:init-presentations [])

(defn swank-repl:create-repl [target]
  ;; target is always nil
  [__name__ __name__])

(defn swank-send [data]
  "Sends DATA in the form of a quoted expression to emacs."
  (setv encoded (.encode (hy.repr data)))
  (print "sending: " encoded)
  (.sendall *conn* (.encode f"{(len encoded):06x}"))
  (.sendall *conn* encoded))

(defn swank-recv []
  (when-let [length (*conn*.recv 6)]
    (-> (length.decode)
        (int 16)
        *conn*.recv
        .decode
        hy.read)))

(defn current-thread-id []
  (threading.get_native_id))

(defn swank-repl:listener-eval [string]
  (setv dict (. sys.modules [*module*] __dict__)
        last-expr None
        result None
        io-output "")

  (try
    (setv parsed (ast.parse string "<repl>"))
    (when (and parsed.body (isinstance (last parsed.body) ast.Expr))
      (setv last-expr (parsed.body.pop)))
    (with [out (io.StringIO)
           _ (contextlib.redirect_stdout out)
           _ (contextlib.redirect_stderr out)]
      (exec (compile parsed "<repl>" "exec") dict)
      (when last-expr
        (setv result (eval (compile (ast.Expression last-expr.value) "<repl>" "eval")
                           dict)))
      (setv io-output (out.getvalue)))
    (except [e Exception]
      (setv result e)))
  (when io-output
    (swank-send [:write-string io-output None (current-thread-id)])
    (assert (= `(:write-done ~(hy.as-model (current-thread-id))) (swank-recv))))
  (when (is-not result None)
    (setv presentation-id (len *presentations*))
    (.append *presentations* result)
    (swank-send [:presentation-start presentation-id :repl-result])
    (swank-send [:write-string (str result) :repl-result])
    (swank-send [:presentation-end presentation-id :repl-result])
    (swank-send [:write-string "\n" :repl-result])))

(defn swank::menu-choices-for-presentation-id [id]
  None)

(defn swank::describe-to-string [object]
  "Return string describing object."
  (wat.str.gray object))

(defn swank:lookup-presented-object [id]
  "Return object associated with presentation ID."
  (get *presentations* (hy.eval id)))

(defn cl:list [#* items]
  items)

(defn swank::swank-pprint [values]
  "Pretty print VALUES to a string."
  (with [s (io.StringIO)]
    (for [value values]
      (pprint value :stream s))
    (s.getvalue)))

(defn swank:fuzzy-completions [prefix module]
  "Use jedi to get completions."
  [(lfor completion (.complete (jedi.Script :code prefix) 1 (len prefix) :fuzzy True)
         ;; name score chunks type
         [completion.name nil nil completion.type])
   ;; interrupted-p always nil
   nil])

(defn swank:operator-arglist [name module]
  "Returns the arglist if name is a function."
  (+= name "(")
  (when-let [signatures (.get-signatures (jedi.Script :code name) 1 (len name))]
    (.to-string (first signatures))))

(defn swank []
  (with [s (socket.socket socket.AF_INET socket.SOCK_STREAM)]
    (s.setsockopt socket.SOL_SOCKET socket.SO_REUSEADDR 1)
    (s.bind #("127.0.0.1" 8000))
    (s.listen)
    (global *conn* *module*)
    (with [*conn* (first (s.accept))]
      (while (setx msg (swank-recv))
        (if (= (first msg) :emacs-rex)
            (let [[form module thread id] (rest msg)]
              (setv *module* (hy.eval module))
              (swank-send [:return {:ok (hy.eval form)} (hy.eval id)]))
            (print f"unknown: {msg-type}"))))))

(setv thread (Thread :target swank))
(thread.start)
(thread.join)
