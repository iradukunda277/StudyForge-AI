
"""The one StudyForge launcher: ``python run.py``."""
from __future__ import annotations

import argparse
import json
import os
import socket
import threading
import urllib.request
import webbrowser

import uvicorn


def port_available(port):
    with socket.socket(socket.AF_INET,socket.SOCK_STREAM) as connection:
        return connection.connect_ex(('127.0.0.1',port))!=0


def is_studyforge(port):
    try:
        with urllib.request.urlopen(f'http://127.0.0.1:{port}/health',timeout=.6) as response:
            return json.load(response).get('service')=='studyforge'
    except Exception:
        return False


def main():
    parser=argparse.ArgumentParser(description='StudyForge AI conversational workspace')
    parser.add_argument('--port',type=int,default=int(os.getenv('STUDYFORGE_PORT','5055')))
    parser.add_argument('--no-browser',action='store_true')
    args=parser.parse_args()
    host=os.getenv('STUDYFORGE_HOST','127.0.0.1')
    if host not in ('127.0.0.1','localhost','::1'):
        raise SystemExit('Keep STUDYFORGE_HOST local; public deployment has not been approved or hardened.')
    if not 1024<=args.port<=65535:parser.error('Port must be between 1024 and 65535')
    if is_studyforge(args.port):
        url=f'http://127.0.0.1:{args.port}'
        print('StudyForge AI is already running at '+url,flush=True)
        if not args.no_browser:webbrowser.open_new_tab(url)
        return
    port=next((candidate for candidate in range(args.port,min(args.port+20,65536))
               if port_available(candidate)),None)
    if port is None:raise SystemExit('No free StudyForge port was found.')
    url=f'http://127.0.0.1:{port}'
    print(f'StudyForge AI\nOpen {url}\nPress Ctrl+C to stop.',flush=True)
    if not args.no_browser:threading.Timer(1.2,lambda:webbrowser.open_new_tab(url)).start()
    uvicorn.run('studyforge.server:app',host=host,port=port,reload=False,proxy_headers=False)


if __name__=='__main__':main()
