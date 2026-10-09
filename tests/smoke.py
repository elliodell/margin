import json, urllib.request
BASE='http://127.0.0.1:19483'
def req(path, data=None):
    r=urllib.request.Request(BASE+path, data=json.dumps(data).encode() if data is not None else None, headers={'Content-Type':'application/json'})
    return json.load(urllib.request.urlopen(r))
b=req('/api/demo',{})
print('BOOK',b['id'])
print(req('/api/books/'+b['id']+'/generate',{'chapter':0,'voice':'am_michael'}))
