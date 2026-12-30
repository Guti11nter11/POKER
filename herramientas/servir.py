import http.server, sys, os
WEB="/home/user/POKER/agente/farol/web"; MOD="/home/user/POKER/agente/farol/modelos"
class H(http.server.SimpleHTTPRequestHandler):
    extensions_map={**http.server.SimpleHTTPRequestHandler.extensions_map,'.wasm':'application/wasm','.js':'text/javascript'}
    def translate_path(self,p):
        p=p.split('?')[0].split('#')[0]
        return (MOD+p[8:]) if p.startswith('/modelos/') else WEB+(p if p!='/' else '/index.html')
    def end_headers(self): self.send_header('Cache-Control','no-store'); super().end_headers()
    def log_message(self,*a): pass
http.server.ThreadingHTTPServer(('127.0.0.1',8123),H).serve_forever()
