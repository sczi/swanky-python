(require hyrule [unless -> ap-if])
(import hyrule [rest flatten]
        threading [Thread]
        socket
        os
        sys
        ast
        wat)

(defn first [iter]
  "Return the first element of ITER."
  (get iter 0))

(defn last [iter]
  "Return the last element of ITER."
  (get iter -1))

(defmacro cl:progn [#* args]
  "alias for do"
  `(do ~@args))

;; print things how elisp wants them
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
  (setv list [])
  (for [item (dict.items)]
    (list.extend item))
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

(defn swank-repl:listener-eval [string]
  (print *module*)
  (setv dict (. sys.modules [*module*] __dict__)
        [last-expr result] [None None])

  (try
    (setv parsed (ast.parse string "<repl>"))
    (when (and parsed.body (isinstance (last parsed.body) ast.Expr))
      (setv last-expr (parsed.body.pop)))
    (exec (compile parsed "<repl>" "exec") dict)
    (when last-expr
      (setv result (eval (compile (ast.Expression last-expr.value) "<repl>""eval")
                         dict)))
    (except [e Exception]
      (setv result e)))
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
  (wat.str.gray object))

(defn swank:lookup-presented-object [id]
  (get *presentations* (hy.eval id)))

(defn swank []
  (with [s (socket.socket socket.AF_INET socket.SOCK_STREAM)]
    (s.setsockopt socket.SOL_SOCKET socket.SO_REUSEADDR 1)
    (s.bind #("127.0.0.1" 8000))
    (s.listen)
    (global *conn* *module*)
    (with [*conn* (first (s.accept))]
      (while (setx length (*conn*.recv 6))
        (setv [msg-type #* msg-args]
              (-> (length.decode)
                  (int 16)
                  *conn*.recv
                  .decode
                  hy.read))
        (if (= msg-type :emacs-rex)
            (let [[form module thread id] msg-args]
              (setv *module* (hy.eval module))
              (swank-send [:return {:ok (hy.eval form)} (hy.eval id)]))
            (print f"unknown: {msg-type}"))))))

(setv thread (Thread :target swank))
(thread.start)
(thread.join)
