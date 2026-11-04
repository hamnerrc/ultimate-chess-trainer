#!/usr/bin/env python3
"""
Where each rating band's opening prep ends: the deck's leaf cards, with the
position after the band's answer. Writes data/best_leaves.json:
{band: [{"line": [san...], "key": key after answer, "prob": p}]}
"""

import json

import chess

from bm.common import BANDS, LEAVES_JSON, ROOT, board_of, key_of


def load_data():
    s = (ROOT / "web" / "data.js").read_text()
    return json.loads(s[s.index("{") : s.rindex("}") + 1])


def main():
    d = load_data()
    cards = d["cards"]
    out = {}
    for band in BANDS:
        ranked = d["bands"].get(str(band), [])
        lines = d.get("bandLines", {}).get(str(band), {})
        entries = []
        for i, p, *rest in ranked:
            index = rest[0] if rest else 0
            c = cards[i]
            line = lines.get(str(i), [c[5]])[0]
            entries.append((i, p, index, tuple(line)))
        by_line = {e[3] for e in entries}
        parents = {e[3][:-2] for e in entries if len(e[3]) >= 2}
        leaves = []
        for i, p, index, line in entries:
            if line in parents:
                continue
            c = cards[i]
            uci, san = (c[1], c[2]) if not index else (c[7][index - 1][0], c[7][index - 1][1])
            board = board_of(c[0])
            board.push(chess.Move.from_uci(uci))
            leaves.append({"line": list(line) + [san], "key": key_of(board), "prob": p})
        out[str(band)] = leaves
        print(band, "deck", len(entries), "leaves", len(leaves),
              "avg ply", round(sum(len(l["line"]) for l in leaves) / max(1, len(leaves)), 1))
    LEAVES_JSON.write_text(json.dumps(out))


if __name__ == "__main__":
    main()
