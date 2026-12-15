"""Word timing from Kokoro v1 encoder durations. No model file is modified."""
import mmap
import re
import math
import traceback


def load_engine(ort, Kokoro, model, voices, options):
    def session(source):
        return ort.InferenceSession(source, sess_options=options, providers=["CPUExecutionProvider"])

    if hasattr(Kokoro, "create_timed"):
        try:
            # Both original v1.0 exports declare the 1-D int64 frame counts
            # feeding CumSum as GraphProto.value_info (13). Promote this exact
            # declaration to GraphProto.output (12) in a private copy only.
            info = b'\x6a\x2e\x0a\x18/encoder/Gather_output_0\x12\x12\x0a\x10\x08\x07\x12\x0c\x0a\x0a\x12\x08unk__358'
            with open(model, "rb") as f, mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_COPY) as graph:
                pos = graph.rfind(info)
                if pos >= 0 and graph.find(info) == pos:
                    graph[pos] = 0x62
                    runtime = session(graph[:])
                    outputs = [o.name for o in runtime.get_outputs()]
                    if outputs == ["audio", "/encoder/Gather_output_0"]:
                        runtime._model_path = model  # from_session validates the original path
                        engine = Kokoro.from_session(runtime, voices)
                        engine.has_timings = True
                        return runtime, engine
        except Exception:
            traceback.print_exc()
    runtime = session(model)
    return runtime, Kokoro.from_session(runtime, voices)


def _complete(text, timings, seconds, tokenizer, lang):
    """Match original words to runs of timed phones, never divide audio by text length."""
    if not timings:
        return []
    groups = []
    phones = ''.join(t.phoneme for t in timings)
    for m in re.finditer(r"[^\s.,;:!?…—–“”\"()\[\]{}]+", phones):
        if any(c.isalpha() for c in m.group()):
            groups.append((timings[m.start()].start, timings[m.end()-1].end))
    words = re.findall(r"\w+(?:['’\-‑]\w+|(?<=\d)[.,]\d+)*|[&%+=$£€]", text)
    if not words or not groups:
        return []
    # eSpeak often fuses a preposition and article ("in the" -> ɪnðə).
    # Split at the actual article phones, not a fraction of the audio.
    counts = [1] * len(words)
    for i, word in enumerate(words):
        if not word.isalpha():
            p = tokenizer.phonemize(word, lang)
            counts[i] = sum(any(c.isalpha() for c in s) for s in re.split(r'[\s.,;:!?…]+', p))
    if not all(counts):
        return []
    if sum(counts) != len(groups):
        runs = [m for m in re.finditer(r"[^\s.,;:!?…—–“”\"()\[\]{}]+", phones)
                if any(c.isalpha() for c in m.group())]
        rebuilt = []
        i = 0
        while i < len(runs):
            m = runs[i]
            word_index = len(rebuilt)
            if word_index >= len(words):
                return []
            n = counts[word_index]
            if i+n > len(runs):
                return []
            following = words[word_index+1].lower() if word_index+1 < len(words) else ''
            suffix = None
            if following == 'the':
                suffix = re.search(r'ð[əɪi]ː?$', m.group())
            elif following == 'a' and words[word_index].lower() in ('for','of','on','in','as','at','with','to'):
                suffix = re.search(r'[əɐ]$', m.group())
            if n == 1 and suffix and suffix.start() and words[word_index].lower() in (
                    'in','on','at','of','for','with','to','from','by','as','and','through','over','under','into'):
                split = m.start()+suffix.start()
                rebuilt.extend([(groups[i][0], timings[split-1].end),
                                (timings[split].start, groups[i][1])])
            else:
                rebuilt.append((groups[i][0], groups[i+n-1][1]))
            i += n
        if len(rebuilt) != len(words):
            return []
        groups, counts = rebuilt, [1]*len(words)
    result, index, previous = [], 0, 0
    for word, count in zip(words, counts):
        begin, end = groups[index][0], groups[index+count-1][1]
        index += count
        if not (math.isfinite(begin) and math.isfinite(end)):
            return []
        begin, end = max(0., begin), min(seconds, end)
        if begin < previous or end <= begin:
            return []
        result.append((begin, end-begin, word))
        previous = end
    return result


def boundaries(text, timings, seconds, tokenizer, lang):
    """Keep the original fast path; recover corroborated words in a mixed passage."""
    if not timings:
        return []
    try:
        full = _complete(text, timings, seconds, tokenizer, lang)
        if full:
            return full
    except (ValueError, IndexError):
        pass
    from difflib import SequenceMatcher
    # Ask eSpeak for reference phones only. Never regenerate the audio.
    tokens = list(re.finditer(r"\w+(?:['’\-‑]\w+|(?<=\d)[.,]\d+)*|[&%+=$£€]", text))
    if not tokens:
        return []
    refs = tokenizer.phonemize('; '.join(m.group() for m in tokens), lang).split(';')
    if len(refs) != len(tokens):
        return []
    def sound(c):
        return c.isalpha() and c not in 'ˈˌː'
    actual = [(i, t.phoneme) for i,t in enumerate(timings) if sound(t.phoneme)]
    expected = [''.join(c for c in r if sound(c)) for r in refs]
    matcher = SequenceMatcher(None, ''.join(expected), ''.join(c for _,c in actual), autojunk=False)
    mapping = {a+k:b+k for a,b,n in matcher.get_matching_blocks() for k in range(n)}
    result, offset, previous = [], 0, 0
    for m, ref in zip(tokens, expected):
        first = mapping.get(offset)
        offset += len(ref)
        last = mapping.get(offset-1)
        if not ref or first is None or last is None or last-first+1 != len(ref):
            continue
        if any(mapping.get(offset-len(ref)+j) != first+j for j in range(len(ref))):
            continue
        lo, hi = actual[first][0], actual[last][0]
        if len(ref) < 3 and ((lo and not timings[lo-1].phoneme.isspace() and
                             timings[lo-1].phoneme not in 'ˈˌ') or
                            (hi+1 < len(timings) and sound(timings[hi+1].phoneme))):
            continue
        begin, end = max(0.,timings[lo].start), min(seconds,timings[hi].end)
        if previous <= begin < end:
            result.append((begin, end-begin, m.group(), m.start()))
            previous = end
    return result
