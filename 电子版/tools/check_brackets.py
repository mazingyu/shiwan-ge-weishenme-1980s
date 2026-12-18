"""检查发布正文的括号配对、残留注音和逐段拼音对齐。只读，不需要 OCR 缓存。"""
import json
import re
from pathlib import Path

PAIRS = dict(zip('（〔［【(', '）〕］】)'))
RESIDUE = re.compile(r'[a-zA-Z]{2,}[］〕】]|[【「〔［][a-zA-Z]+门］')


def problems(text, py):
    stack = []
    for pos, ch in enumerate(text):
        if ch in PAIRS:
            stack.append((pos, ch))
        elif ch in PAIRS.values():
            if not stack or PAIRS[stack[-1][1]] != ch:
                yield f'右括号 {ch} 不匹配（第 {pos + 1} 字）'
            else:
                stack.pop()
    for pos, ch in stack:
        yield f'左括号 {ch} 未闭合（第 {pos + 1} 字）'
    for match in RESIDUE.finditer(text):
        yield f'疑似注音残片 {match.group()}'
    if len(re.findall(r'[一-鿿]', text)) != len(py.split()):
        yield '汉字数与拼音数不符'


def main():
    files = sorted((Path(__file__).resolve().parents[1] / 'data/vols').glob('*.js'))
    if not files:
        raise SystemExit('没有找到分册数据')
    total = errors = 0
    for path in files:
        data = json.loads(path.read_text(encoding='utf-8').split('=', 1)[1].strip().rstrip(';'))
        for article in data['articles']:
            total += 1
            for j, (text, py) in enumerate(zip(article['paras'], article['py'], strict=True), 1):
                for issue in problems(text, py):
                    print(f"{path.stem} 第{article['n']}篇 第{j}段 {issue}")
                    errors += 1
    print(f'{len(files)} 册，{total} 篇，{errors} 项待核')
    return int(errors > 0)


if __name__ == '__main__':
    raise SystemExit(main())
