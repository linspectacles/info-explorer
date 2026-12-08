# Local offline acquisition for LinSpectacles; GPL-3.0-or-later.
from pathlib import Path
import os, re, shutil, subprocess, stat, hashlib, gzip, bz2, lzma, zlib
import select, selectors, time, io, threading, json
from .library_engine import check_stop, Stopped, LibraryError, wait_process, reap_process, capture_environment

COMPRESS = ('.gz', '.bz2', '.xz', '.lzma', '.zst', '.Z')
DEFAULT_ROOTS = ('/usr/local/share/info', '/usr/share/info', '/usr/local/info', '/usr/info')
LIMIT = 16 * 1024 * 1024
LZMA_MEMORY_LIMIT = 128 * 1024 * 1024
SOURCE_ERRORS = (OSError, ValueError, RuntimeError, EOFError, zlib.error, lzma.LZMAError)


def manual_paths(report=None, stop=None):
    """GNU Info path order; empty components insert conventional defaults."""
    report = {} if report is None else report
    if stop is not None: check_stop(stop)
    raw = os.environ.get('INFOPATH', '')
    values = raw.split(':')
    report['explicit_roots'] = [str(Path(v).expanduser().absolute()) for v in values if v]
    return list(dict.fromkeys(Path(p).expanduser().absolute() for v in values for p in ([v] if v else DEFAULT_ROOTS)))


def _allowed(path, roots):
    return any(path.is_relative_to(r) for r in roots)


def _external_read(stream, suffix, stop):
    tool = shutil.which('zstd' if suffix == '.zst' else 'uncompress')
    if not tool:
        raise ValueError(f'No decompressor available for {suffix}')
    args = [tool, '-d', '-c', '-M128MB'] if suffix == '.zst' else [tool, '-c']
    with subprocess.Popen(args, stdin=stream, stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL, start_new_session=True, env=capture_environment()) as proc:
        data = bytearray()
        deadline = time.monotonic() + 15
        try:
            while True:
                check_stop(stop)
                if time.monotonic() >= deadline:
                    raise ValueError('Decompression timed out')
                if not select.select([proc.stdout], [], [], .05)[0]:
                    continue
                chunk = os.read(proc.stdout.fileno(), min(65536, LIMIT - len(data) + 1))
                if not chunk:
                    break
                if len(data) + len(chunk) > LIMIT:
                    raise ValueError('Decompressed manual exceeds size limit')
                data.extend(chunk)
            if wait_process(proc, stop, deadline):
                raise ValueError(f'Invalid or unsupported {suffix} data')
            return bytes(data)
        except Stopped:
            raise
        except LibraryError as exc:
            raise ValueError(str(exc)) from exc
        finally:
            reap_process(proc)


def _read_lzma(stream, stop):
    """Bound decoder memory and output; support concatenated XZ streams."""
    raw = stream.read(LIMIT + 1)
    if not raw or len(raw) > LIMIT:
        raise ValueError('Empty or oversized LZMA source')
    data = bytearray()
    pos = 0
    while pos < len(raw):
        check_stop(stop)
        start = pos
        decoder = lzma.LZMADecompressor(format=lzma.FORMAT_AUTO,
                                        memlimit=LZMA_MEMORY_LIMIT)
        while not decoder.eof:
            check_stop(stop)
            if decoder.needs_input:
                chunk = raw[pos:pos + 65536]
                if not chunk:
                    raise ValueError('Truncated LZMA stream')
                pos += len(chunk)
            else:
                chunk = b''
            data.extend(decoder.decompress(chunk, max_length=min(65536, LIMIT + 1 - len(data))))
            if len(data) > LIMIT:
                raise ValueError('Decompressed manual exceeds size limit')
        pos -= len(decoder.unused_data)
        if raw[start:start+6] == b'\xfd7zXZ\x00':
            padding = pos
            while pos < len(raw) and raw[pos] == 0:
                pos += 1
            if (pos-padding) % 4:
                raise ValueError('Invalid XZ stream padding')
    return bytes(data)


def _read_source(path, stop):
    # Open a regular file without following a replaced final symlink or blocking
    # on a replaced FIFO. Read through EOF to validate compression and aliases.
    fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW | os.O_CLOEXEC)
    with os.fdopen(fd, 'rb') as stream:
        st = os.fstat(stream.fileno())
        if not stat.S_ISREG(st.st_mode) or st.st_size > LIMIT:
            raise ValueError('Not a bounded regular source')
        if path.suffix in ('.zst', '.Z'):
            return _external_read(stream, path.suffix, stop)
        if path.suffix in ('.xz', '.lzma'):
            return _read_lzma(stream, stop)
        opener = {'.gz': gzip.GzipFile, '.bz2': bz2.BZ2File}.get(path.suffix)
        def read_all(source):
            data = bytearray()
            while True:
                check_stop(stop)
                chunk = source.read(min(65536, LIMIT + 1 - len(data)))
                if not chunk:
                    return bytes(data)
                data.extend(chunk)
                if len(data) > LIMIT:
                    raise ValueError('Decompressed manual exceeds size limit')
        if opener:
            with opener(stream) if opener is not gzip.GzipFile else opener(fileobj=stream) as source:
                return read_all(source)
        return read_all(stream)


MAX_RECORDS = 100000
MAX_DIRECTORY_ENTRIES = 200000


def _stat_key(st):
    return [st.st_dev, st.st_ino, st.st_mode, st.st_size, st.st_mtime_ns, st.st_ctime_ns]


def _source_attributes(path):
    """Ordinary attributes of a source name and its resolved regular file."""
    path = Path(path)
    link = path.lstat()
    try:
        resolved = path.resolve(strict=True)
    except RuntimeError as exc:
        raise ValueError('Symbolic link cycle') from exc
    st = resolved.stat()
    if not stat.S_ISREG(st.st_mode) or st.st_size > LIMIT:
        raise ValueError('Not a bounded regular source')
    return [str(path), str(resolved), _stat_key(link), _stat_key(st)]


def source_evidence(path, root, roots, stop):
    check_stop(stop)
    item = _source_attributes(path)
    target = Path(item[1])
    if not _allowed(target, roots): raise ValueError('Info source outside configured roots')
    return target, json.dumps([item], ensure_ascii=True, separators=(',', ':'))


def source_unchanged(signature, stop):
    """Check the already resolved alias chain without rereading manual text."""
    evidence = json.loads(signature)
    for item in evidence:
        check_stop(stop)
        if _source_attributes(item[0]) != item:
            return False
    return bool(evidence)


# GNU Info files contain unit-separator-delimited nodes, not roff pages.
_HEADER = re.compile(r'(?:^|,)[ \t]*(File|Node|Next|Prev|Up):[ \t]*')
_DIR_ENTRY = re.compile(r'^\*[ \t]+([^:]+):[ \t]*\(([^)]+)\)(.*)$')

def stem(name):
    for suffix in COMPRESS:
        if name.endswith(suffix): name=name[:-len(suffix)]; break
    return name[:-5] if name.endswith('.info') else name

def manual_name(name):
    return stem(Path(name).name)

def native_name(header):
    return manual_name(node_header(header).get("File", ""))

def node_identity(path, node):
    return hashlib.sha256(os.fsencode(path)+b'\0'+node.encode('utf-8')).hexdigest()

def node_header(body):
    line=body.split('\n',1)[0]
    matches=list(_HEADER.finditer(line))
    return {m.group(1):line[m.end():matches[i+1].start() if i+1<len(matches) else len(line)].strip() for i,m in enumerate(matches)}

def decode(data):
    # Texinfo can emit an explicit coding declaration. UTF-8 is the default;
    # older manuals without one use a documented Latin-1 fallback.
    match=re.search(br'(?i)\bcoding:[ \t]*([a-z0-9_-]+)',data[:4096])
    if match:
        coding=match.group(1).decode('ascii')
        try: return data.decode(coding)
        except (LookupError, UnicodeError): pass
    try: return data.decode('utf-8')
    except UnicodeDecodeError: return data.decode('latin-1')

def parse_nodes(data):
    text=decode(data).replace('\r\n','\n')
    nodes={}
    for part in text.split('\x1f')[1:]:
        part=part.lstrip('\r\n\x0c')
        if not part.startswith('File:'): continue
        header=node_header(part)
        node=header.get('Node','')
        if not node or not header.get('File'): raise ValueError('Malformed Info node header')
        if node in nodes: raise ValueError(f'Duplicate Info node: {node}')
        nodes[node]=part.rstrip('\n\x0c')+'\n'
    return nodes

def _menu_entries(lines, category='Uncategorised', *, headings=False):
    """Read native menu entries including indented continuation descriptions."""
    result=[]; pending=None
    def flush():
        if pending is not None:
            name,node,section,parts=pending
            result.append((name,node,section,' '.join(parts)))
    for line in lines:
        if line.startswith('\x1f'): break
        match=_DIR_ENTRY.fullmatch(line)
        if match:
            flush(); pending=None
            # A node target ends with a period followed by whitespace or EOL.
            tail=match.group(3)
            end=re.search(r'\.(?=[ \t]|$)',tail)
            if end is None: continue
            name=manual_name(match.group(2))
            node=tail[:end.start()].strip() or 'Top'
            desc=tail[end.end():].strip()
            pending=(name,node,category,[desc] if desc else [])
        elif line.startswith(('*','File:')) or not line.strip():
            flush(); pending=None
        elif line[0].isspace():
            if pending is not None: pending[3].append(line.strip())
        else:
            flush(); pending=None
            if headings: category=line.strip()
    flush()
    return result


def directory_entries(data):
    """Read the actual dir Top menu, retaining all node targets."""
    # str.splitlines treats the Info unit separator as a newline on some
    # inputs; explicitly split the native records before parsing the menu.
    text=decode(data).replace('\r\n','\n')
    for part in text.split('\x1f'):
        lines=part.split('\n')
        for i,line in enumerate(lines):
            if line.strip()=='* Menu:':
                return _menu_entries(lines[i+1:],headings=True)
    return []


def embedded_entries(data):
    """Texinfo emits directory metadata in the preamble of formatted Info."""
    preamble=decode(data).replace('\r\n','\n').split('\x1f',1)[0]
    categories=[]; block=None; result=[]
    for line in preamble.split('\n'):
        if block is not None:
            if line.strip()=='END-INFO-DIR-ENTRY':
                for category in categories or ['Uncategorised']:
                    result.extend(_menu_entries(block,category))
                block=None; categories=[]
            else: block.append(line)
        elif line.startswith('INFO-DIR-SECTION '):
            category=line[len('INFO-DIR-SECTION '):].strip()
            if category: categories.append(category)
        elif line.strip()=='START-INFO-DIR-ENTRY':
            block=[]
        elif not line.strip():
            # Native metadata may contain blank lines between declarations.
            pass
    return result


def node_metadata(node, indexed, embedded):
    """Exact node entries first; Top entries provide manual-level fallback.

    The inherited shell has one category column. Prefer the first explicit
    category, and use the first nonempty description for the same target.
    """
    exact=[e for e in indexed+embedded if e[1]==node]
    top=[e for e in indexed+embedded if e[1]=='Top']
    category=next((e[2] for e in exact+top if e[2]!='Uncategorised'),'Uncategorised')
    description=next((e[3] for e in exact+top if e[3]),'')
    return category,description

def load_manual(path, roots, stop, metadata=None):
    evidence=[]; bodies={}; total=0
    def read(candidate):
        nonlocal total
        target,sig=source_evidence(candidate,str(path.parent),roots,stop)
        before=json.loads(sig)[0]; data=_read_source(target,stop)
        if _source_attributes(candidate)!=before: raise ValueError('Info source changed during read')
        total+=len(data)
        if total>128*1024*1024: raise ValueError('Split Info manual exceeds size limit')
        evidence.append(before)
        return data,target
    data,target=read(path)
    def add(data,target):
        if metadata is not None: metadata.extend(embedded_entries(data))
        for node,body in parse_nodes(data).items():
            if node in bodies: raise ValueError(f'Duplicate Info node: {node}')
            bodies[node]=(body,target)
    add(data,target)
    text=decode(data)
    indirect=next((part for part in text.split('\x1f') if part.lstrip('\r\n\x0c').startswith('Indirect:\n')),None)
    if indirect is not None:
        entries=indirect.lstrip('\r\n\x0c').splitlines()[1:]
        for line in entries:
            check_stop(stop)
            if not line.strip(): continue
            m=re.fullmatch(r'([^/:]+):\s*([0-9]+)\s*',line)
            if not m or m.group(1) in ('.','..'): raise ValueError('Invalid Info indirect entry')
            name=m.group(1); base=target.parent/name
            part=next((p for p in [base,*[Path(str(base)+ext) for ext in COMPRESS]] if p.is_file()),None)
            if part is None: raise ValueError(f'Missing Info split file: {name}')
            payload,resolved=read(part); add(payload,resolved)
    if not bodies: raise ValueError('No readable Info nodes')
    signature=json.dumps(evidence,ensure_ascii=True,separators=(',', ':'))
    if not source_unchanged(signature,stop): raise ValueError('Info manual changed during acquisition')
    return bodies,signature

def discover(roots, stop, report=None):
    report={} if report is None else report
    warnings=report.setdefault('warnings',[]); directories=report.setdefault('directories',[])
    listed=report.setdefault('listed',{}); complete=report.setdefault('complete_paths',set())
    canonical=list(dict.fromkeys(Path(r).resolve() for r in roots)); report['roots']=[str(r) for r in canonical]
    records=[]; total=0
    metadata_report=report.setdefault('metadata',[])
    outcomes=report.setdefault('outcomes',[])
    report['failed_sources']=0
    candidates=[]; by_name={}; matched=set()
    # Collect every dir index before acquiring manuals, in INFOPATH order.
    for root in canonical:
        check_stop(stop)
        try:
            children=[]
            for child in root.iterdir():
                check_stop(stop)
                if len(children)>=MAX_DIRECTORY_ENTRIES: raise ValueError('Info directory entry limit exceeded')
                children.append(child)
        except Stopped: raise
        except SOURCE_ERRORS as exc:
            state='Missing' if isinstance(exc,FileNotFoundError) else 'Read failed'
            directories.append(dict(path=str(root),state=state,detail=str(exc)))
            if state!='Missing' or str(root) in report.get('explicit_roots',[]): warnings.append(f'{root}: {exc}')
            continue
        listed[str(root)]={p.name for p in children}; directories.append(dict(path=str(root),state='Accessible',detail=''))
        entries=[]; directory_state='Missing'; directory_detail=''
        directory=next((p for p in [root/'dir',*[root/('dir'+x) for x in COMPRESS]] if p.is_file()),None)
        if directory:
            try:
                target,_=source_evidence(directory,str(root),canonical,stop)
                entries=directory_entries(_read_source(target,stop))
                directory_state='Read'; directory_detail=f'{len(entries)} directory entries'
                if not entries: directory_state='No recognised entries'
            except Stopped: raise
            except SOURCE_ERRORS as exc:
                directory_state='Read failed'; directory_detail=str(exc)
                warnings.append(f'{directory}: {exc}')
        stats=dict(path=str(root),directory=str(directory) if directory else '',state=directory_state,detail=directory_detail,dir_entries=len(entries),matched_dir_entries=0,embedded_entries=0,manuals=0,nodes=0,categorised=0,described=0)
        metadata_report.append(stats)
        for i,entry in enumerate(entries):
            by_name.setdefault(entry[0],[]).append((len(metadata_report)-1,i,entry))
        candidates.append((root,children,stats))
    for root,children,stats in candidates:
        for path in sorted(children):
            check_stop(stop)
            name=stem(path.name)
            raw=path.name
            for ext in COMPRESS:
                if raw.endswith(ext): raw=raw[:-len(ext)]; break
            # Only inspect direct files inside configured Info directories. A
            # dotted filename alone does not disqualify a native Info document.
            if raw=='dir' or re.search(r'\.info-\d+$',raw): continue
            if not (path.is_file() or path.is_symlink()): continue
            numbered=bool(re.search(r'-\d+$',raw) and not raw.endswith('.info'))
            known=raw.endswith('.info') or name in by_name or ('.' not in raw and not numbered)
            try:
                embedded=[]
                bodies,signature=load_manual(path,canonical,stop,embedded)
            except Stopped: raise
            except SOURCE_ERRORS as exc:
                # A nonstandard name is not evidence that a non-Info file is
                # a failed manual. Only known candidates count as failures.
                if known:
                    warnings.append(f'{path}: {exc}')
                    outcomes.append(dict(path=str(path),state='Source failed',detail=str(exc)))
                    report['failed_sources']+=1
                continue
            native=[native_name(body) for body,_ in bodies.values()]
            # Bare numbered split pieces are not separate manuals. Permit a
            # genuine numbered manual whose own File header identifies it.
            if numbered and name not in by_name and name not in native: continue
            complete.add(str(path))
            names=set([name,*native])
            indexed_matches=sorted((item for n in names for item in by_name.get(n,[])),key=lambda item:item[:2])
            indexed=[item[2] for item in indexed_matches]
            for source,i,_ in indexed_matches:
                if (source,i) not in matched:
                    metadata_report[source]['matched_dir_entries']+=1
                    matched.add((source,i))
            embedded=[e for e in embedded if e[0] in names]
            stats['embedded_entries']+=len(embedded); stats['manuals']+=1
            for node,(body,target) in bodies.items():
                category,description=node_metadata(node,indexed,embedded)
                stats['nodes']+=1; stats['categorised']+=category!='Uncategorised'; stats['described']+=bool(description)
                total+=len(body.encode('utf-8'))
                if len(records)>=MAX_RECORDS or total>512*1024*1024: raise LibraryError('Info discovery size or record limit exceeded')
                records.append(dict(id=node_identity(str(path),node),name=name,node=node,section=category,description=description,path=str(path),target=str(target),root=str(root),signature=signature,error='',body=body))
    records.sort(key=lambda r:(r['name'].casefold(),r['node'].casefold(),r['path']))
    return records,warnings

def confirmed_absent(path, report):
    path=Path(path)
    if str(path) in report.get('complete_paths',set()): return True
    for parent in path.parents:
        names=report.get('listed',{}).get(str(parent))
        if names is not None: return path.relative_to(parent).parts[0] not in names
    return False


# Parse native single-line Info menu entries and *note references.  Double
# colon means the label is also the destination node.
REFERENCE_RE = re.compile(r"(?:\*note[ \t\n]+([^:\x1f]{1,256}?)(?:::|:[ \t\n]*(?:\([^\n)]+\))?[^\x1f]{0,256}?[.,](?=\s|$))|^\*[ \t]+([^:\x1f]{1,256}?)(?:::|:[ \t\n]*(?:\([^\n)]+\))?[^\x1f]{0,256}?\.(?=\s|$)))", re.I|re.M)
def reference_target(value):
    value=' '.join(value.split())
    if value.endswith('::'):
        label=re.sub(r'^\*(?:note\s+|\s+)', '', value[:-2],flags=re.I)
        return '',label.strip()
    label,sep,target=value.partition(':')
    target=target.strip()
    if target.endswith(('.',',')): target=target[:-1]
    return split_target(target) if sep else ('','')

def split_target(value):
    value=value.strip()
    if value.startswith('(') and ')' in value:
        manual,node=value[1:].split(')',1)
        return manual_name(manual),node.strip() or 'Top'
    return '',value
