"""Servidor de Farol con la app de mentira, para ver la página del piloto en marcha."""
import asyncio, sys, tempfile, pathlib
sys.path.insert(0,'/home/user/POKER/agente/tests')
import numpy as np
from PIL import Image, ImageDraw
from fake_app import FakeApp
from test_pilot import FakeSource
from farol import service as sm
from farol.brain import Brain
from farol.server import Server, serve
from farol.service import Service
brain=Brain(); src=FakeSource(FakeApp(brain,6,seed=8)); src.advance()
def paint(self):
    im=Image.new('RGB',(1280,720),(20,80,60)); d=ImageDraw.Draw(im)
    v=self.view
    for s in v.seats: d.rectangle([s.box.x,s.box.y,s.box.x+s.box.w,s.box.y+s.box.h],fill=(30,30,30)); d.text((s.box.x+8,s.box.y+8),f"{s.name}\n{s.stack}",fill='white')
    for b in v.buttons.values(): d.rectangle([b.box.x,b.box.y,b.box.x+b.box.w,b.box.y+b.box.h],fill=(180,60,20)); d.text((b.box.x+8,b.box.y+14),b.text,fill='white')
    d.text((600,300),' '.join(v.board)+f'  bote {v.pot}',fill='white'); d.text((600,480),' '.join(v.hole),fill='white')
    d.point((self.version%1280,719),fill='red')
    return np.asarray(im)
FakeSource.grab=paint
FakeSource.stop_requested=lambda self: False
sm.open_source=lambda settings: src
class R:
    def interpret(self,img,profile): return src.interpret(img)
async def main():
    sv=Service(folder=pathlib.Path(tempfile.mkdtemp())); sv._tools=(R(),brain)
    runner,port=await serve(8788,Server(sv)); print(port,flush=True)
    await asyncio.Event().wait()
asyncio.run(main())
