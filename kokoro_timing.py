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
    # Align in utterance order. Context changes vowels (e.g. "a" /eɪ/ →
    # /ɐ/, "to" /tu/ → /tə/) and can erase the space between two words.
    # A phone still has its own encoder start/end even inside a fused run.
    from itertools import accumulate
    cuts = set(accumulate(map(len, expected)))
    source = ''.join(expected)
    spoken = ''.join(c for _, c in actual)
    matcher = SequenceMatcher(None, source, spoken, autojunk=False)
    # Each reference sound points to an inclusive interval of actual phones.
    # This also handles a single reference vowel expanding to a diphthong.
    mapping = {a+k:(b+k, b+k) for a,b,n in matcher.get_matching_blocks() for k in range(n)}
    vowels = set("aeiouɑɐɒæɛəɚɜɝɪɨᵻɔʊʌɤøœɘɞɶʏɯ")
    for op, a, b, i, j in matcher.get_opcodes():
        # British linking R belongs to the preceding word ("there is").
        # Only absorb it at a word cut between two aligned vowels.
        if (op == "insert" and a in cuts and 0 < a < len(source)
                and spoken[i:j] == "ɹ" and source[a-1] in vowels and source[a] in vowels
                and mapping.get(a-1, (None, None))[1] == i-1
                and mapping.get(a, (None, None))[0] == j):
            mapping[a-1] = (i-1, i)
            continue
        if op != "replace" or max(b-a, j-i) > 3:
            continue
        # A reduced vowel may replace a diphthong. Only use phones bounded
        # by matches, and never distribute time according to text length.
        if not (set(source[a:b]) <= vowels and set(spoken[i:j]) <= vowels):
            continue
        if a and mapping.get(a-1, (None, None))[1] != i-1:
            continue
        if b < len(source) and mapping.get(b, (None, None))[0] != j:
            continue
        if b-a == j-i:
            mapping.update((a+k, (i+k, i+k)) for k in range(b-a))
        elif not any(a < cut < b for cut in cuts):
            mapping.update((k, (i, j-1)) for k in range(a, b))

    def boundary(at):
        if at <= 0 or at >= len(actual):
            return True
        return any(t.phoneme.isspace() or t.phoneme in ".,;:!?…—–"
                   for t in timings[actual[at-1][0]+1:actual[at][0]])

    result, offset, previous = [], 0, 0
    for m, ref in zip(tokens, expected):
        left = offset
        offset += len(ref)
        if not ref or any(k not in mapping for k in range(left, offset)):
            continue
        first, last = mapping[left][0], mapping[offset-1][1]
        # Short words inside a longer run need corroboration on BOTH sides.
        # This accepts "on the" spoken as /ɔnðə/ and rejects stray matches.
        if not boundary(first) and (left == 0 or mapping.get(left-1, (None, None))[1] != first-1):
            continue
        if not boundary(last+1) and mapping.get(offset, (None, None))[0] != last+1:
            continue
        if any(mapping[k][0] > mapping[k-1][1]+1 for k in range(left+1, offset)):
            continue
        lo, hi = actual[first][0], actual[last][0]
        begin, end = max(0.,timings[lo].start), min(seconds,timings[hi].end)
        if previous <= begin < end:
            result.append((begin, end-begin, m.group(), m.start()))
            previous = end
    # US connected speech can turn a final /t/ and a following article
    # into a tap and schwa. Repair only missing pairs, after normal alignment,
    # so no existing timestamp, offset or match decision can change.
    if lang == "en-us" and "ɾ" in spoken and len(result) + 2 <= len(tokens):
        by_offset = {row[3]: row for row in result}
        for n in range(1, len(tokens)):
            word, article = tokens[n-1:n+1]
            if (article.group().lower() != "a" or expected[n] != "eɪ"
                    or not text[word.end():article.start()].isspace()
                    or word.start() in by_offset or article.start() in by_offset):
                continue
            ref = expected[n-1]
            if len(ref) < 2 or ref[-1] != "t" or ref[-2] not in vowels:
                continue
            # Both adjacent words must already be timed (or this is an
            # utterance edge). Consume exactly the sounds between them.
            before = by_offset.get(tokens[n-2].start()) if n > 1 else None
            after = by_offset.get(tokens[n+1].start()) if n+1 < len(tokens) else None
            if (n > 1 and not before) or (n+1 < len(tokens) and not after):
                continue
            lo = before[0] + before[1] if before else 0.
            hi = after[0] if after else seconds
            gap = [k for k, (idx, _) in enumerate(actual)
                   if timings[idx].start >= lo - 1e-8 and timings[idx].end <= hi + 1e-8]
            if len(gap) != len(ref) + 1:
                continue
            first, last = gap[0], gap[-1]
            if (spoken[first:last+1] not in (ref[:-1] + "ɾə", ref[:-1] + "ɾɐ")
                    or not boundary(first) or not boundary(last+1)
                    or any(boundary(k) for k in range(first+1, last+1))):
                continue
            begin = timings[actual[first][0]].start
            tap = timings[actual[last-1][0]].end
            vowel = timings[actual[last][0]]
            if lo - 1e-8 <= begin < tap <= vowel.start < vowel.end <= hi + 1e-8:
                by_offset[word.start()] = (begin, tap-begin, word.group(), word.start())
                by_offset[article.start()] = (vowel.start, vowel.end-vowel.start, article.group(), article.start())
        if len(by_offset) > len(result):
            return sorted(by_offset.values(), key=lambda row: row[3])
    return result
