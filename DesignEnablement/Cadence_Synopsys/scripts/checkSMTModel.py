#!/usr/bin/env python3
"""Check that the model in a Z3 result satisfies every assert of its SMT input.

Usage: checkSMTModel.py Z3_COMMAND INPUT.smt2 RESULT.z3

Z3 can print "sat" with a model that breaks a hard constraint. With Z3 4.8.5 this happened on
DFFRNQ_X1 (2F_4T, ET, MPO2): ((_ at-most 1) GR_V_m2r0c300 GL_V_m2r0c320 GL_V_m2r0c360) had two
members true, and the layout built from that model had two overlapping M0 segments, which
shorted two signal nets. The script asserts every model value on top of the original
constraints and asks Z3 again. It exits 0 when the result is sat. Otherwise it prints the
unsat core (constraints and model values that cannot all hold) and exits 1, so the flow stops
before convSMTResult.pl. It also exits 1 when Z3 rejects any input form, since a dropped assert
cannot be checked, and prints the input line of each rejected form. It reads the model after
the sat line, so both the "(model" output of Z3 4.8.5 and the bare "(" of newer Z3 work.
"""
import bisect
import os
import re
import subprocess
import sys
import tempfile

SKIP = ('(check-sat', '(get-model', '(get-objectives', '(minimize', '(maximize')


def forms(path):
    """Yield (is_comment, text, first_line) for each top-level form or comment line of an SMT file."""
    buf, depth, start = [], 0, 0
    with open(path) as f:
        for n, line in enumerate(f, 1):
            if not buf:
                s = line.lstrip()
                if not s or s.startswith(';'):
                    yield True, line, n
                    continue
                start = n
            buf.append(line)
            depth += line.count('(') - line.count(')')
            if depth <= 0:
                yield False, ''.join(buf), start
                buf, depth = [], 0
    if buf:
        yield False, ''.join(buf), start


def input_line(starts, check_line):
    """Map a line of the check file to the input line it was copied from, or None for a model value line."""
    i = bisect.bisect_right([c for c, _ in starts], check_line) - 1
    if i < 0 or starts[i][1] is None:
        return None
    return starts[i][1] + check_line - starts[i][0]


def main():
    if len(sys.argv) != 4:
        print(__doc__)
        return 2
    z3, smt, result = sys.argv[1:4]
    out_lines = open(result).read().splitlines()
    at = next((i for i, l in enumerate(out_lines) if l.strip() in ('sat', 'unsat', 'unknown')), None)
    status = out_lines[at].strip() if at is not None else None
    if status != 'sat':
        print(f'checkSMTModel: FAIL {result}: solver status is {status}, there is no model to check')
        return 1
    model = '\n'.join(out_lines[at + 1:])
    pairs = re.findall(r'\(define-fun (\S+) \(\) (?:Bool|\(_ BitVec \d+\))\s+(true|false|#b[01]+|#x[0-9a-fA-F]+)\)', model)
    if not pairs:
        print(f'checkSMTModel: FAIL {result}: no model values found')
        return 1
    n_asserts = 0
    starts = []
    written = 1
    fd, check = tempfile.mkstemp(suffix='.check.smt2', dir=os.path.dirname(os.path.abspath(result)))
    with os.fdopen(fd, 'w') as o:
        o.write('(set-option :produce-unsat-cores true)\n')
        for is_comment, form, first in forms(smt):
            s = form.lstrip()
            if is_comment or s.startswith(SKIP):
                continue
            if s.startswith('(assert'):
                n_asserts += 1
                body = form.strip()[len('(assert'):-1]
                text = f'(assert (! {body} :named c{n_asserts}))\n'
            else:
                text = form if form.endswith('\n') else form + '\n'
            starts.append((written + 1, first))
            o.write(text)
            written += text.count('\n')
        starts.append((written + 1, None))
        for k, (name, value) in enumerate(pairs, 1):
            o.write(f'(assert (! (= {name} {value}) :named m{k}))\n')
        o.write('(check-sat)\n(get-unsat-core)\n')
    run = subprocess.run([z3, '-smt2', check], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, universal_newlines=True)
    lines = run.stdout.splitlines()
    answer = [l for l in lines if not l.startswith('(error')]
    errors = [l for l in lines if l.startswith('(error') and 'unsat core is not available' not in l]
    verdict = answer[0].strip() if answer else 'none'
    if errors:
        print(f'checkSMTModel: FAIL {smt}: Z3 rejected {len(errors)} forms and dropped them, so the model cannot be checked against this input')
        for e in errors[:10]:
            m = re.match(r'\(error "line (\d+) column \d+: (.*)"\)$', e)
            orig = input_line(starts, int(m.group(1))) if m else None
            print(f'  rejected: input line {orig}: {m.group(2)}' if orig else f'  rejected: {e}')
        os.remove(check)
        return 1
    if verdict == 'sat':
        os.remove(check)
        print(f'checkSMTModel: OK {result}: {len(pairs)} model values satisfy {n_asserts} asserts')
        return 0
    core = answer[1].strip('() ').split() if len(answer) > 1 else []
    print(f'checkSMTModel: FAIL {result}: the model does not satisfy the constraints (check: {verdict}), check file kept: {check}')
    print('  unsat core, these constraints and model values cannot all hold (the core need not be minimal):')
    wanted = {int(c[1:]) for c in core if c.startswith('c')}
    values = {int(c[1:]) for c in core if c.startswith('m')}
    k = 0
    for is_comment, form, _ in forms(smt):
        if not is_comment and form.lstrip().startswith('(assert'):
            k += 1
            if k in wanted:
                print(f'  constraint: {" ".join(form.split())[:400]}')
    for k in sorted(values):
        print(f'  model value: {pairs[k - 1][0]} = {pairs[k - 1][1]}')
    return 1


if __name__ == '__main__':
    sys.exit(main())
