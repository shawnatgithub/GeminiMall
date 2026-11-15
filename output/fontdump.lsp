;;; fontdump.lsp v3 -- 导出当前图纸的字体依赖清单(只读诊断, 不保存不修改)
;;; 用法: (setq *fdout* "D:/out.txt") (load "fontdump.lsp") (c:fd)
;;;       不设 *fdout* 时默认写 D:/Codex/ChoukaiManager/output/font_dump.txt

(vl-load-com)

(defun dfmt (e c / v)
  (if (setq v (cdr (assoc c e))) (vl-princ-to-string v) ""))

(defun bump (lst key / p)
  (if (setq p (assoc key lst))
    (setq lst (subst (cons key (1+ (cdr p))) p lst))
    (setq lst (cons (cons key 1) lst)))
  lst)

(defun fd-body (f / s e en ss i ty fn bf txt hist shist out)
  ;; ---------- 元信息 ----------
  (write-line (strcat "META|file|" (getvar "DWGNAME")) f)
  (write-line (strcat "META|codepage|" (getvar "DWGCODEPAGE")) f)
  (write-line (strcat "META|defaulttextstyle|" (getvar "TEXTSTYLE")) f)
  (write-line (strcat "META|mtextfont|" (getvar "MTEXTFONT")) f)
  (write-line (strcat "META|ftr_map|" (cond ((findfile "@.ftr")) (t "-"))) f)
  (write-line (strcat "META|acad_support_path|" (getenv "ACAD")) f)
  ;; ---------- STYLE 表: 字体文件 + 本机能否找到 ----------
  (while (setq s (tblnext "STYLE" (if s nil T)))
    (setq e (entget (tblobjname "STYLE" (cdr (assoc 2 s)))))
    (setq fn (dfmt e 3))
    (setq bf (dfmt e 4))
    (write-line
      (strcat "STYLE|" (dfmt e 2)
              "|font=" fn
              "|fontFound=" (if (= fn "") "-" (if (findfile fn) "Y" "N"))
              "|fontResolved=" (cond ((findfile fn)) (t "-"))
              "|bigfont=" bf
              "|bigFound=" (if (= bf "") "-" (if (findfile bf) "Y" "N"))
              "|bigResolved=" (cond ((findfile bf)) (t "-")))
      f)
    (write-line (strcat "  RAWENT|" (vl-prin1-to-string e)) f))
  ;; ---------- 实体统计 / 文字样式使用 / 文本样例 ----------
  (if (setq ss (ssget "_X" (list '(0 . "*"))))
    (progn
      (setq i 0)
      (while (< i (sslength ss))
        (setq en (ssname ss i) e (entget en) ty (dfmt e 0))
        (setq hist (bump hist ty))
        (if (or (= ty "TEXT") (= ty "MTEXT") (= ty "ATTRIB") (= ty "ATTDEF"))
          (progn
            (setq shist (bump shist (dfmt e 7)))
            (setq txt (dfmt e 1))
            (if (and (> (strlen txt) 0) (< (length out) 400)
                     (not (member txt out)))
              (setq out (cons (strcat "TEXT|" (dfmt e 7) "|" ty "|" txt) out)))))
        (setq i (1+ i)))
      (write-line (strcat "META|sslen|" (itoa (sslength ss))) f)))
  (foreach h (vl-sort hist (function (lambda (a b) (> (cdr a) (cdr b)))))
    (write-line (strcat "ENTTYPE|" (car h) "|" (itoa (cdr h))) f))
  (foreach h (vl-sort shist (function (lambda (a b) (> (cdr a) (cdr b)))))
    (write-line (strcat "USEDSTYLE|" (car h) "|" (itoa (cdr h))) f))
  (foreach t (reverse out) (write-line t f))
  (write-line "DONE" f))

(defun c:FD (/ f path)
  (setq path (if (and (boundp '*fdout*) *fdout*)
               *fdout*
               "D:/Codex/ChoukaiManager/output/font_dump.txt"))
  (setq f (open path "w"))
  (if f
    (progn
      (fd-body f)
      (close f)
      (princ (strcat "\nFONTDUMP-OK: " path)))
    (princ (strcat "\nFONTDUMP-ERR: cannot open " path))))
