"""Reconstruct the prior standalone input, without reusing its model-derived captions."""
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import sys

from standalone_photo_packets import prepare


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def save(path, obj):
    with path.open('x') as f:
        json.dump(obj, f, ensure_ascii=False)


def stage(base, ocr, root):
    os.umask(0o077)
    freeze = json.loads((base / 'freeze.json').read_bytes())
    prior = base / 'predictions.json'
    if digest(prior) != freeze['prediction_sha256']:
        raise ValueError("Unsealed prior run")
    inputs = freeze['inputs_and_responses']
    # No previous prediction, topic, grade, user answer, or generated caption enters a packet.
    data = json.loads(prior.read_bytes())
    cards = []
    parts = {}
    split = {'Y':'video','M':'tracks','A':'purchases','D':'calendar','B':'archive_activity',
             'K':'archive_activity','O':'other','L':'photoindex','X':'other','R':'archive_video','H':'motion'}
    (root/'text').mkdir(mode=0o700)
    (root/'jpg').mkdir(mode=0o700)
    blocks = ocr.read_text().split('<article ')[1:]
    photos = []
    for r in data['evidence']:
        c = {k:r[k] for k in ('id','action','source','date','event','stable_id')}
        if r.get('photo'):
            key = r['id']
            if not re.fullmatch('[PS][0-9]{4,}',key):
                raise ValueError("Unexpected image name")
            src = base/'photos'/(key+'.jpg')
            if src.is_symlink() or digest(src)!=r['image_sha256']:
                raise ValueError("Photo changed")
            c.update(photo=True,image_sha256=r['image_sha256'],context='')
            if key.startswith("P"):
                block=blocks[len(photos)]
                prefix=re.search(r'<small>#([a-f0-9]{12})</small>',block)[1]
                if c['date'] not in block.split('</header>')[0]:
                    raise ValueError("OCR or manifest order changed")
                # The original stable filename prefix is needed only by the OCR join.
                name=prefix+hashlib.sha256(key.encode()).hexdigest()[:20]+'.jpg'
                shutil.copyfile(src, root/'jpg'/name)
                kind={'Camera capture':'captured','Saved image':'saved','Screenshot':'screenshot'}[r['action']]
                photos.append(dict(file=name,created=r['date'],kind=kind))
        else:
            if c["source"]=="user":
                raise ValueError("Personal answers are not discovery inputs")
            c['context']=r['context']
            section=split[c['id'][0]]
            if section=='tracks' and c['action'] not in ('Library track','Playlist item','Recently played','Explicit like','Rating'):
                section='albums'
            parts.setdefault(section,[]).append(c)
        cards.append(c)
    if len(set(c['id'] for c in cards))!=freeze['evidence_count'] or len(cards)!=freeze['evidence_count']:
        raise ValueError("Changed record inventory")
    for part,rows in parts.items():
        if part in ('tracks','albums'):
            rows.sort(key=lambda c:(c['context'].casefold(),c['id']))
        packet=root/'text'/(part+'.txt')
        packet.write_text('\n'.join(json.dumps([r[k] for k in ('id','source','action','date','context')],
            ensure_ascii=False,separators=(',',':'))for r in rows)+('\n' if part.startswith('archive_') else ''))
        if digest(packet)!=inputs['text/'+packet.name]:
            raise ValueError('Text digest changed for '+part)
    save(root/'evidence.json',cards)
    save(root/'jpg'/'manifest.json',{'photos':photos})
    prepare(root,ocr)
    for r in cards:
        if r['source']=='profile_photos':
            filename=r['id']+'.jpg'
            shutil.copyfile(base/'photos'/filename,root/'vision'/filename)
    proof = {p:digest(root/p) for p in inputs if (p.startswith('text/') and p.endswith('.txt'))
             or p.startswith('vision/sheet-') or (p.startswith('vision/S') and p.endswith('.jpg'))}
    if any(v!=inputs[k] for k,v in proof.items()):
        raise ValueError('Packet mismatch '+str([k for k in proof if proof[k]!=inputs[k]][:5]))
    save(root/'proof.json',dict(inputs=proof,snapshot=data['snapshot'],cards=digest(root/'evidence.json'),
         source_seal=freeze['prediction_sha256']))
    print(len(proof),'input hashes match the frozen run',flush=True)


if __name__=='__main__':
    stage(*map(Path,sys.argv[1:]))
