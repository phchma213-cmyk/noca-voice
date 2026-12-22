"""Fake keyboard and windows: nothing touches the real screen."""
import os, struct, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import hands as h
class R:
    def __init__(s,c,b):s.status_code,s.b=c,b
    def json(s):return s.b
    def raise_for_status(s):pass
sent=[];front=[111];owners={111:'calc.exe',222:'windowsterminal.exe',333:'chrome.exe'};refuse=[];onget=[None]
class Api:
    n=0
    def get(s,*a,**k):
        if onget[0]:front[0]=onget[0]
        s.n+=1;return R(200,{"data":{"state":{"header":{"state_id":"g"}}}})
    def post(s,u,json):
        mode=refuse.pop(0) if refuse else 'ok'
        if mode=='stale':return R(409,{"ok":False,"error":{"code":"state_stale"}})
        if mode=='focus':return R(200,{"ok":True,"data":{"results":[{"execution":{"status":"refused"},"error":{"code":"visual_focus_precondition_failed"}}],"final_successor_state_id":None}})
        sent.append((front[0],json["actions"][0]["action"]));return R(200,{"ok":True,"data":{"results":[{"execution":{"status":"dispatched"}}],"final_successor_state_id":"n"}})
class U:
    def __getattr__(s,k):return lambda *a:1
    def GetForegroundWindow(s):return front[0]
    def WindowFromPoint(s,p):return front[0]
    def GetAncestor(s,h,n):return h
h.api,h.u32,h.owner,h.clipboard,h.settled,h.grab=Api(),U(),lambda w:owners[w],lambda n=None:None,lambda *a:h.ImageGrab.Image.new('RGB',(1920,1080)),lambda:h.ImageGrab.Image.new('RGB',(1920,1080))
h.mmap=None;h.signals=bytearray(20);h.time.sleep=lambda s:None
def cmd(f,run=1,stops=0,new=0,c=[0]):c[0]+=1;h.signals[:20]=struct.pack('5i',run,stops,new,c[0],f);h.state=None
bad=0
def t(name,f,ok,n):
    global bad
    sent.clear();g=h.api.n
    try:f();r='done'
    except ValueError as e:r=str(e)
    good=(r=='done')==ok and len(sent)==n;bad+=not good;print('ok ' if good else 'BAD',name,'|',r[:75],sent)
cmd(111);front[0]=111;t('normal typing',lambda:h.type_text('a'),True,1)
front[0]=222;t('user switched to terminal',lambda:h.type_text('a'),False,0)
front[0]=333;t('user switched to browser',lambda:h.type_text('a'),False,0)
h.look();t('after looking again it may type',lambda:h.type_text('a'),True,1)
front[0]=222;h.look();t('terminal is always blocked',lambda:h.press_keys(['enter']),False,0)
cmd(111);front[0]=111;refuse[:]=['stale'];t('old state is retried once',lambda:h.press_keys(['a']),True,1)
cmd(111);h.state='x';refuse[:]=['focus'];onget[0]=222;t('today: refused, then terminal came forward',lambda:h.type_text('64*37='),False,0);onget[0]=None
cmd(111);front[0]=222;t('switched before the first step',lambda:h.type_text('a'),False,0)
cmd(111);front[0]=333;t('click after a switch',lambda:h.click(5,5),False,0);t('drag after a switch',lambda:h.drag(5,5,9,9),False,0)
front[0]=111;t('normal click',lambda:h.click(5,5),True,1)
cmd(111,run=0);front[0]=111;t('stopped: nothing moves',lambda:h.do_steps([{"do":"keys","keys":["a"]}]*5),False,0)
cmd(111);t('30 steps with drags',lambda:h.do_steps([{"do":"drag","x1":1,"y1":2,"x2":3,"y2":4}]*30),True,30)
t('31 steps refused whole',lambda:h.do_steps([{"do":"keys","keys":["a"]}]*31),False,0)
cmd(111);o=h.step
def st(*a,**k):o(*a,**k);len(sent)==2 and h.signals.__setitem__(slice(0,20),struct.pack('5i',1,1,0,struct.unpack('5i',h.signals)[3],111))
h.step=st;t('stop said during steps',lambda:h.do_steps([{"do":"keys","keys":["a"]}]*9),False,2)
def st(*a,**k):o(*a,**k);len(sent)==3 and h.signals.__setitem__(slice(0,20),struct.pack('5i',1,1,1,struct.unpack('5i',h.signals)[3],111))
h.step=st;cmd(111,stops=1);t('new words pause the steps',lambda:h.do_steps([{"do":"keys","keys":["a"]}]*9),False,3)
print('FAILED' if bad else 'all pass');os._exit(bad)
