#!/usr/bin/env python3
"""EXO narrative translator v4.6; Python 3.10+, translate-shell."""
import argparse
import json
import urllib.request
from concurrent.futures import ThreadPoolExecutor, wait, FIRST_COMPLETED
from collections import deque
import re
import sqlite3
import subprocess
import time
import sys
import random
import os
import tempfile
import shutil
from pathlib import Path

# Keep syntax outside translation requests. Unknown markup is skipped.
MACRO = re.compile(r'\[[^\[\]\r\n]*\]')
SAFE = re.compile(r"[\w .,!?;:'’…—–()\-\u2018\u201c\u201d%&+$@«»]+", re.UNICODE)
# A bare dash is a separator; "- prose" is display text and must be translated.
CONTROL = re.compile(r'^\s*(?:[~>=/#]|\*+=|-\s*$)')
PREFIX = re.compile(r'^\s*(?:(?:\*+\s*)|(?:-\s+))?')
EXCLUDED = {'example.exo', 'unimplemented_memories.exo'}

# Prose alternatives such as [They|She|He] are safe to translate branch by branch.
ALT = re.compile(r'\[([^\[\]\r\n]*\|[^\[\]\r\n]*)\]')
BRANCH = re.compile(r"[^\W](?:[^\W]|[^\w\[\]|=])*", re.UNICODE)
# Branches collected for the current file; used to validate fragments.
BRANCHES = set()


def is_alternative(match):
    inner = match.group(0)[1:-1]
    if '|' not in inner:
        return False
    if re.match(r'\s*(?:if|else|elseif|endif|end|or)\b', inner, re.I):
        return False
    if '=' in inner:
        return False
    return all(BRANCH.fullmatch(part.strip()) for part in inner.split('|') if part.strip())


def macro_skeleton(match):
    if is_alternative(match):
        return f'[ALT:{match.group(0)[1:-1].count("|") + 1}]'
    return match.group(0)


def alternatives(text):
    for match in ALT.finditer(text):
        if is_alternative(match):
            yield match


def spans(line):
    if CONTROL.match(line) or '/*' in line or '*/' in line:
        return
    start = PREFIX.match(line).end()
    end = line.find('//', start)
    if end == -1:
        end = len(line.rstrip('\r\n'))
    end = len(line[:end].rstrip())
    body = line[start:end]
    plain = MACRO.sub('', body)
    # Conditional macros are protected like any other macro; the prose around
    # them is translated. Lines with nothing outside the macro are skipped.
    if not plain or any(c in plain for c in '[]~>=<\\`{}'):
        return
    if valid(body) and re.search(r'[A-Za-z]', plain):
        yield start, end


def signature(text):
    macros = tuple(macro_skeleton(m) for m in MACRO.finditer(text))
    plain = MACRO.sub('', text)
    return macros, plain.count('_'), plain.count('"')


def version_number(text):
    try:
        return float(text[1:])
    except (TypeError, ValueError):
        return 0.0


def rejection(t, source=None):
    if not t: return 'empty response'
    if any(c in t for c in '\r\n\t'): return 'multiline or tab'
    if t != t.strip(): return 'outer whitespace'
    plain = MACRO.sub('', t)
    if not any(c.isalpha() for c in plain): return 'no letters'
    if any(c in plain for c in '[]~>=<\\`{}*/#'): return 'unsafe syntax'
    if not SAFE.fullmatch(plain.replace('"', '').replace('_', '')): return 'unsupported character'
    if source is not None:
        # signature() already guarantees every macro is kept, in order.
        if signature(t)[0] != signature(source)[0]: return 'macro signature changed'
        sq, tq = signature(source)[2], signature(t)[2]
        if source.startswith('"') and not t.startswith(('"', '“')): return 'leading dialogue quote moved'
        if source.endswith('"') and not t.endswith(('"', '”')): return 'trailing dialogue quote moved'
        if sq and not tq: return 'dialogue quotes removed'
        if sq % 2 != tq % 2: return 'dialogue quote parity changed'
        if signature(t)[1] % 2 and signature(t)[1] != signature(source)[1]: return 'unpaired emphasis'
        if CONTROL.match(t): return 'control prefix'
        if '//' in t: return 'comment delimiter'
    return None


def quality(t, source, retry=False):
    # An unchanged long segment is always a failure; emphasis loss is retried once.
    if t == source and len(source.split()) >= 4:
        return 'untranslated'
    if not retry and signature(source)[1] >= 2 and signature(t)[1] == 0:
        return 'emphasis lost'
    if not retry and source in BRANCHES:
        # A choice branch is a fragment: models tend to finish it like a sentence.
        if re.search(r'[.;!?]', t) and not re.search(r'[.;!?]', source):
            return 'branch punctuation added'
        if ';' in t and ';' not in source:
            return 'branch expanded to a list'
    return None


def valid(t, source=None):
    return rejection(t, source) is None


class ContentError(ValueError):
    def __init__(self, reason, targets=()):
        super().__init__(reason)
        self.targets = targets


def protect(source):
    tokens = []
    def replace(m):
        token = f'ZXM{len(tokens):04d}XZ'
        tokens.append((token, m.group()))
        return token
    if 'ZXM' in source: return source, []
    return MACRO.sub(replace, source), tokens


def restore(target, tokens):
    for token, macro in tokens:
        pattern = re.compile(re.escape(token), re.I)
        if len(pattern.findall(target)) != 1:
            raise ContentError('macro placeholder lost or duplicated', [target])
        target = pattern.sub(lambda m: macro, target, count=1)
    return target


def process(raw, translate):
    result = []
    count = 0
    in_comment = False
    for line in raw.splitlines(keepends=True):
        if in_comment or '/*' in line:
            in_comment = line.rfind('/*') > line.rfind('*/') if '/*' in line else '*/' not in line
            result.append(line)
            continue
        edits = list(spans(line))
        count += len(edits)
        for start, end in reversed(edits):
            old = line[start:end]
            new = translate(old)
            if new != old and not valid(new, old):
                raise ValueError(f'Unsafe translation: {old!r} -> {new!r}')
            line = line[:start] + new + line[end:]
        result.append(line)
    return ''.join(result), count


def decode_batch(output, size, engine):
    if engine == 'bing':
        output = output.replace(r'\n', '\n')
    lines = output.strip().splitlines()
    if len(lines) != 2 * size + 1:
        raise ContentError('Unexpected batch line count', [output])
    for i in range(size + 1):
        if lines[2*i] != f'ZXQ{i+1:04d}QXZ':
            raise ContentError('Missing or reordered delimiter', [output])
    targets = lines[1::2]
    if any(not valid(t) or re.search(r'ZXQ\d+QXZ', t, re.I) for t in targets):
        raise ContentError('Unsafe batch translation', targets)
    return targets


def payload_for(items):
    return '\n'.join([part for i,s in enumerate(items,1) for part in (f'ZXQ{i:04d}QXZ',s)] + [f'ZXQ{len(items)+1:04d}QXZ'])


PROMPT = ("You are a professional English (en) to Brazilian Portuguese (pt-BR) translator. "
          "Your goal is to accurately convey the meaning and nuances of the original English text "
          "while adhering to Brazilian Portuguese grammar, vocabulary, and cultural sensitivities.\n"
          "Preserve the source markup exactly: keep every [...] macro unchanged and in the same order, "
          "keep every _..._ emphasis pair around the corresponding translated words, keep the same "
          "dialogue quotes, and never translate or reorder anything inside square brackets.\n"
          "Produce only the Brazilian Portuguese translation on a single line, without any additional "
          "explanations or commentary. Please translate the following English text into Brazilian Portuguese:\n\n\n")


def normalize(target, source):
    # Only explicit alternatives, or separately quoted short alternatives.
    lines = [x.strip() for x in target.splitlines() if x.strip()]
    if len(lines) > 1 and len(source) <= 100:
        explicit = len(lines) >= 3 and all(lines[i].lower() == 'ou:' for i in range(1,len(lines),2)) and len(lines)%2 == 1
        quoted = all(re.fullmatch(r'["“][^"“”]+["”]', x) for x in lines)
        if explicit or quoted:
            target = lines[0]
    # Never edit inside macros.
    parts = re.split(r'(\[[^\[\]\r\n]*\])', target)
    for i in range(0,len(parts),2):
        parts[i] = re.sub(r'(?<!\*)\*([^*\r\n]+)\*(?!\*)', r'_\1_', parts[i])
        # Straight quotes keep the dialogue parity check meaningful; models mix
        # typographic and ASCII quotes inside the same line.
        parts[i] = parts[i].replace('“', '"').replace('”', '"')
    target = ''.join(parts)
    # Quotes in EXO prose are typography; retain the source quote shape when possible.
    # Repair a boundary quote the model dropped on an unbalanced dialogue fragment.
    if source.startswith('"') and target.startswith('“'):
        target = '"' + target[1:]
    if source.endswith('"') and target.endswith('”'):
        target = target[:-1] + '"'
    n = signature(source)[2]
    if n % 2:
        has_quote = any(c in target for c in '"“”')
        if source.startswith('"') and not target.startswith('"') and not has_quote:
            target = '"' + target
        if source.endswith('"') and not target.endswith('"') and not has_quote:
            target = target + '"'
    if n == 0:
        target = ''.join(x if MACRO.fullmatch(x) else re.sub(r'"([^"\r\n]+)"', r'“\1”', x) for x in re.split(r'(\[[^\[\]\r\n]*\])',target))
    elif n == 2 and target.startswith('"') and target.endswith('"') and signature(target)[2] > 2:
        inner = target[1:-1]
        inner = ''.join(x if MACRO.fullmatch(x) else re.sub(r'"([^"\r\n]+)"', r'“\1”', x) for x in re.split(r'(\[[^\[\]\r\n]*\])',inner))
        target = '"'+inner+'"'
    elif n == 2 and target.startswith('“') and target.endswith('”') and signature(target)[2] == 0:
        target = '"'+target[1:-1]+'"'
    return target


def request(engine, batch, a, retry=False):
    protected = [protect(source) for source in batch]
    if engine == 'ollama':
        source, tokens = protected[0]
        payload = json.dumps(dict(model=a.model, prompt=PROMPT+source, stream=False,
                                  keep_alive='10m', options=dict(temperature=0.2 if retry else 0.1, num_ctx=8192, seed=43 if retry else 42))).encode()
        req = urllib.request.Request(a.ollama_url.rstrip('/')+'/api/generate', data=payload,
                                     headers={'Content-Type':'application/json'})
        with urllib.request.urlopen(req, timeout=120) as response:
            result = json.load(response)
        if result.get('done') is not True or result.get('done_reason') != 'stop':
            raise ContentError('Incomplete Ollama response', [result.get('response','')])
        targets = [restore(result['response'].strip(), tokens)]
    else:
        payload = payload_for([text for text, _ in protected]) if len(batch) > 1 else protected[0][0]
        r = subprocess.run(['trans','-e',engine,'-b','-no-ansi','-no-autocorrect','-no-init','en:pt-BR',payload],capture_output=True,text=True,encoding='utf-8',timeout=20,check=True)
        if r.stderr.strip():
            print(f'{engine}: {r.stderr.strip()}', file=sys.stderr, flush=True)
        raw = decode_batch(r.stdout,len(batch),engine) if len(batch)>1 else [r.stdout.strip()]
        targets = [restore(text, tokens) for text, (_, tokens) in zip(raw, protected)]
    if len(targets)!=len(batch):
        raise ContentError('wrong target count', targets)
    targets = [normalize(target, source) for source, target in zip(batch, targets)]
    for source, target in zip(batch, targets):
        reason = rejection(target, source) or quality(target, source, retry)
        if reason: raise ContentError(reason, targets)
    return targets


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('source', type=Path)
    p.add_argument('--output', type=Path)
    p.add_argument('--apply', action='store_true')
    p.add_argument('--cache', type=Path, default=Path('exo-cache.sqlite3'))
    p.add_argument('--limit', type=int, default=0, help='Maximum new segments for the whole run')
    p.add_argument('--engines', nargs='+', choices=['ollama','google','bing'], default=['ollama'])
    p.add_argument('--pause', type=float, default=0.0, help='Minimum seconds between calls to the same engine')
    p.add_argument('--ollama-url', default='http://127.0.0.1:11434')
    p.add_argument('--model', default='translategemma:12b')
    p.add_argument('--replace-output', action='store_true', help='Atomically replace existing output files')
    p.add_argument('--strict', action='store_true', help='Do not write files that still have unresolved segments')
    p.add_argument('--allow-partial', action='store_true', help='Deprecated; partial output is the default')
    p.add_argument('--retry-rejected', action='store_true', help='Deprecated; rejected segments are retried every run')
    p.add_argument('--reject-log', type=Path, default=Path('exo-rejections-v46.jsonl'))
    p.add_argument('--warning-log', type=Path, default=Path('exo-warnings-v46.jsonl'))
    a = p.parse_args()
    if a.limit < 0 or a.pause < 0: p.error('Negative limit or pause')
    if not a.apply:
        print('Dry run: no translation is requested; use --apply --output DIR.', file=sys.stderr, flush=True)
    files = sorted(a.source.glob('*.exo')) if a.source.is_dir() else [a.source]
    files = [f for f in files if f.name not in EXCLUDED]
    if not files: p.error('No EXO files found')
    if a.apply and not a.output: p.error('--apply requires --output')
    if a.apply and any(e != 'ollama' for e in a.engines) and not shutil.which('trans'): p.error('trans not found')
    if a.apply and any((a.output/f.name).resolve()==f.resolve() for f in files): p.error('Output would overwrite source')
    engines = list(dict.fromkeys(a.engines))
    policy = json.dumps(['v4.6', engines, a.model if 'ollama' in engines else None, a.ollama_url if 'ollama' in engines else None])
    db = sqlite3.connect(a.cache) if a.apply else None
    if db:
        db.execute('CREATE TABLE IF NOT EXISTS cache_v41 (policy TEXT NOT NULL, source TEXT NOT NULL, target TEXT NOT NULL, engine TEXT NOT NULL, PRIMARY KEY(policy, source))')
        # Separate metadata keeps existing cache_v41 readers and writers compatible.
        db.execute('CREATE TABLE IF NOT EXISTS cache_v46_fallback (policy TEXT NOT NULL, source TEXT NOT NULL, target TEXT NOT NULL, engine TEXT NOT NULL, branch INTEGER NOT NULL, PRIMARY KEY(policy, source))')
        db.execute('CREATE TABLE IF NOT EXISTS rejected_v43 (policy TEXT, source TEXT, engine TEXT, PRIMARY KEY(policy, source, engine))')
        db.execute('CREATE INDEX IF NOT EXISTS cache_v41_source ON cache_v41(source)')
        db.commit()
    caps = {'google':10,'bing':3,'ollama':1}
    max_caps = caps.copy()
    successes = dict.fromkeys(engines, 0)
    chars = {'google':1500,'bing':500,'ollama':0}
    ready = dict.fromkeys(engines,0.0)
    failures = dict.fromkeys(engines,0)
    done = calls = 0
    started = time.monotonic()
    # The limit bounds unique attempted segments for the whole run.
    selected = set()
    stop = False
    try:
        for f in files:
            BRANCHES.clear()  # Branch-style validation is local to this file.
            raw = f.read_bytes(); text = raw.decode('utf-8')
            segments = {}
            def collect(s):
                segments[s] = None
                for match in alternatives(s):
                    for branch in match.group(1).split('|'):
                        branch = branch.strip()
                        if branch:
                            segments[branch] = None
                            BRANCHES.add(branch)
                return s
            identity,count = process(text,collect)
            if identity.encode('utf-8') != raw: raise ValueError('Round-trip failed')
            print(f'{f.name}: {count} segments, {len(segments)} unique entries',flush=True)
            if not db: continue
            dest = a.output/f.name
            if dest.exists() and not a.replace_output:
                print(f'Skipping existing output: {dest}',flush=True); continue
            for s in segments:
                candidates = db.execute("""
                    SELECT c.policy,c.target,c.engine,f.source IS NOT NULL
                    FROM cache_v41 c LEFT JOIN cache_v46_fallback f
                      ON c.policy=f.policy AND c.source=f.source
                      AND c.target=f.target AND c.engine=f.engine AND f.branch=?
                    WHERE c.source=?
                """,(s in BRANCHES,s)).fetchall()
                ranked = []
                for key,target,origin,fallback in candidates:
                    try: version, old_engines, model, url = json.loads(key)
                    except (ValueError, TypeError): continue
                    if version not in ('v4.6','v4.5','v4.4','v4.3','v4.2'): continue
                    if origin == a.model and model == a.model and url == a.ollama_url and 'ollama' in engines:
                        rank = engines.index('ollama')
                    elif origin in engines and origin != 'ollama': rank = engines.index(origin)
                    else: continue
                    if not valid(target,s): continue
                    reason = quality(target,s)
                    if not reason or (fallback and not quality(target,s,retry=True)):
                        ranked.append((bool(reason),rank,-version_number(version),target))
                if ranked: segments[s] = min(ranked)[3]
            pending = deque(s for s,t in segments.items() if t is None)
            total = len(pending)
            active = {}
            batches = {}
            disabled = set()
            rejected = set()
            # Rejections are retried every run; the table is a report, not a blacklist.
            attempts = {}
            # Reset failure streaks for each file.
            failures = dict.fromkeys(engines, 0)
            def eligible_for(engine, source):
                return (attempts.get((engine,source),0)<2
                        and (not a.limit or source in selected or len(selected)<a.limit)
                        and all(peer in disabled or attempts.get((peer,source),0)>=2
                                for peer in engines[:engines.index(engine)]))
            pool = ThreadPoolExecutor(max_workers=len(engines))
            try:
                while pending or active:
                    for engine in engines:
                        if not pending or engine in disabled or engine in active.values() or ready[engine]>time.monotonic():
                            continue
                        eligible = [s for s in pending if eligible_for(engine,s)]
                        if not eligible: continue
                        batch = []
                        for source in eligible:
                            if len(batch)>=caps[engine]: break
                            if batch and (attempts.get((engine,source),0) or len(payload_for(batch+[source]))>chars[engine]): break
                            if a.limit and source not in selected and len(selected)>=a.limit: break
                            selected.add(source)
                            batch.append(source); pending.remove(source)
                            if attempts.get((engine,source),0): break
                        future = pool.submit(request,engine,batch,a,any(attempts.get((engine,s),0) for s in batch))
                        active[future]=engine; batches[future]=batch; calls+=1
                    if not active:
                        # Provider outages are not content rejections. Stop before
                        # publishing a partial file when every engine is disabled.
                        if pending and len(disabled) == len(engines):
                            raise SystemExit('All engines failed; cache preserved.')
                        for source in list(pending):
                            if all(e in disabled or attempts.get((e,source),0)>=2 for e in engines):
                                pending.remove(source); rejected.add(source); segments[source]=source
                        if not pending: break
                        if a.limit and len(selected)>=a.limit and not any(s in selected and any(e not in disabled and attempts.get((e,s),0)<2 for e in engines) for s in pending):
                            print('Limit reached; stopping this run.', file=sys.stderr, flush=True)
                            stop = True
                            break
                        available = [ready[e] for e in engines if e not in disabled and any(eligible_for(e,s) for s in pending)]
                        if not available: raise SystemExit('All engines failed; cache preserved.')
                        time.sleep(max(0,min(available)-time.monotonic())); continue
                    finished,_ = wait(active,timeout=0.5,return_when=FIRST_COMPLETED)
                    for future in finished:
                        engine=active.pop(future); batch=batches.pop(future)
                        try:
                            targets=future.result()
                        except ContentError as exc:
                            with a.reject_log.open('a', encoding='utf-8') as log:
                                log.write(json.dumps(dict(file=f.name, engine=engine, sources=batch, targets=exc.targets, reason=str(exc), version='4.6', attempt=attempts.get((engine,batch[0]),0)+1), ensure_ascii=False)+'\n')
                            for source in batch:
                                if len(batch)==1:
                                    attempts[engine,source]=attempts.get((engine,source),0)+1
                                    if attempts[engine,source]>=2:
                                        with db: db.execute('INSERT OR REPLACE INTO rejected_v43 VALUES (?,?,?)',(policy,source,engine))
                                pending.append(source)
                            caps[engine]=1
                            successes[engine]=0
                            ready[engine]=time.monotonic()+a.pause
                            print(f'{engine}: rejected content ({exc}); see {a.reject_log}',file=sys.stderr,flush=True)
                            continue
                        except Exception as exc:
                            pending.extend(batch); failures[engine]+=1
                            successes[engine]=0
                            caps[engine]=max(1,min(caps[engine],len(batch)//2))
                            delay=min(300,30*2**min(failures[engine]-1,4)*random.uniform(1,1.2))
                            ready[engine]=time.monotonic()+delay
                            if failures[engine]>=4: disabled.add(engine)
                            print(f'{engine}: {exc}; failures {failures[engine]}; cooldown {delay:.0f}s',file=sys.stderr,flush=True)
                            continue
                        with db:
                            origin = a.model if engine=='ollama' else engine
                            db.executemany('INSERT OR REPLACE INTO cache_v41 VALUES (?,?,?,?)', ((policy,s,t,origin) for s,t in zip(batch,targets)))
                            db.executemany('DELETE FROM cache_v46_fallback WHERE policy=? AND source=?', ((policy,s) for s in batch))
                            # A successful request may have relaxed style on retry,
                            # but unmarked (including legacy) rows remain strict.
                            db.executemany('INSERT INTO cache_v46_fallback VALUES (?,?,?,?,?)',
                                           ((policy,s,t,origin,s in BRANCHES) for s,t in zip(batch,targets)
                                            if quality(t,s) and not quality(t,s,retry=True)))
                        with db:
                            db.executemany('DELETE FROM rejected_v43 WHERE policy=? AND source=? AND engine=?', ((policy,s,engine) for s in batch))
                        segments.update(zip(batch,targets)); done+=len(batch); failures[engine]=0
                        successes[engine]+=1
                        if successes[engine]>=5:
                            caps[engine]=min(max_caps[engine],caps[engine]+1)
                            successes[engine]=0
                        ready[engine]=time.monotonic()+a.pause
                        speed=done/max(time.monotonic()-started,0.001)
                        left=len(pending)+sum(map(len,batches.values()))
                        print(f'{engine}: {total-left}/{total} new; {speed:.2f} segments/s; ETA file {left/speed:.0f}s; {calls} calls',flush=True)
            finally:
                pool.shutdown(wait=True,cancel_futures=True)
            if stop:
                break
            with a.warning_log.open('a', encoding='utf-8') as log:
                for source, target in segments.items():
                    if target is not None and signature(source)[1] != signature(target)[1]:
                        log.write(json.dumps(dict(file=f.name, source=source, target=target, reason='emphasis count changed', version='4.6'), ensure_ascii=False)+'\n')
            print(f'{f.name}: {len(segments)-len(rejected)}/{len(segments)} unique resolved; {len(rejected)} unresolved', flush=True)
            if rejected:
                if a.strict:
                    print(f'{f.name}: {len(rejected)} unresolved; output not written (--strict); cache preserved',file=sys.stderr,flush=True)
                    continue
                print(f'{f.name}: publishing partial output with {len(rejected)} original segments; use --strict to skip',file=sys.stderr,flush=True)
            def apply(s):
                target = segments.get(s)
                if target is None:
                    return s
                def repl(match):
                    if not is_alternative(match):
                        return match.group()
                    def branch(part):
                        value = (segments.get(part) or part).strip()
                        # Emphasis and sentence punctuation have no meaning inside
                        # a choice macro; models add them to isolated fragments.
                        value = value.replace('_', '').strip()
                        if ';' in value and ';' not in part:
                            value = value.split(';')[0].strip()
                        if not re.search(r'[.;!?]', part):
                            value = value.rstrip('.;,')
                        return value or part
                    return '[' + '|'.join(branch(part.strip()) for part in match.group(1).split('|')) + ']'
                return ALT.sub(repl, target)
            out,_=process(text,apply)
            a.output.mkdir(parents=True,exist_ok=True)
            fd,tmp=tempfile.mkstemp(dir=a.output,prefix='.exo-')
            try:
                with os.fdopen(fd,'wb') as stream: stream.write(out.encode('utf-8'))
                if a.replace_output:
                    os.replace(tmp,dest)
                else:
                    os.link(tmp,dest)
            finally:
                if os.path.exists(tmp): os.unlink(tmp)
            print(f'Written: {dest}',flush=True)
    except KeyboardInterrupt:
        raise SystemExit('Interrupted; cache preserved.') from None
    finally:
        if db: db.close()

if __name__ == '__main__':
    main()
