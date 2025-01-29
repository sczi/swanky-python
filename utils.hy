(defn first [iter]
  "Return the first element of ITER."
  (get iter 0))

(defn last [iter]
  "Return the last element of ITER."
  (get iter -1))

(defn run! [function iter]
  "Runs FUNCTION for side effects on each element of ITER. Returns None"
  (for [item iter]
    (function item)))
