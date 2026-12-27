"""Only the anchored source replacement helper is required here."""

def replace(p,search,value):
    t=p.read_text()
    assert t.count(search)==1,(p,search)
    t=t.replace(search,value)
    compile(t,str(p),"exec")
    p.write_text(t)
