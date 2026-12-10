" Vim syntax file for Fiat assembly (.fi)
if exists("b:current_syntax")
  finish
endif

syn match fiatComment ";.*$"
syn match fiatAnnotation "@[A-Za-z_][A-Za-z0-9_.]*"
syn region fiatString start=+"+ skip=+\\"+ end=+"+
syn match fiatClass ":[A-Za-z_][A-Za-z0-9_.]*"
syn match fiatNumber "\<\(0x[0-9A-Fa-f_]\+\|0b[01_]\+\|\d\+\)\>"
syn match fiatLabel "^\s*[.A-Za-z_][A-Za-z0-9_.]*:"
syn keyword fiatKeyword rule let emit if else end begin include with use as assert ghost last fits defined bytes file arg return call push pop

hi def link fiatComment Comment
hi def link fiatAnnotation PreProc
hi def link fiatString String
hi def link fiatClass Type
hi def link fiatNumber Number
hi def link fiatLabel Label
hi def link fiatKeyword Keyword

let b:current_syntax = "fiat"
