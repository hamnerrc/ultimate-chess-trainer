"""
Rule-based themes for a position and its best move (python-chess only).
A position can carry several. These label *what kind of decision* it is,
so practice can be steered by theme instead of by memorising boards.
"""

import chess

VALUES = {chess.PAWN: 1, chess.KNIGHT: 3, chess.BISHOP: 3, chess.ROOK: 5, chess.QUEEN: 9, chess.KING: 100}

# index in this list is what ships in the data
THEMES = [
    "Middlegame",            # 0
    "Endgame with pieces",   # 1
    "Rook endgame",          # 2
    "King and pawn endgame", # 3
    "Defending",             # 4  best move leaves you worse
    "Roughly equal",         # 5
    "Pressing an edge",      # 6  you are clearly better
    "Capture",               # 7
    "Check",                 # 8
    "Quiet move",            # 9
    "Fork",                  # 10 best move forks two pieces
    "Pin",                   # 11 a pin is on the board
    "Hanging piece",         # 12 loose material for either side
    "Back rank",             # 13
    "King safety",           # 14
    "Passed pawn",           # 15
    "Pawn break",            # 16
    "Open file",             # 17
    "Sacrifice",             # 18
    "Exchange",              # 19 trades equal material
    "King activity",         # 20 king move in an endgame
    "Mating attack",         # 21 best line forces mate
    "Promotion",             # 22
]
IDX = {n: i for i, n in enumerate(THEMES)}


def _non_pawn_material(board, color=None):
    total = 0
    for piece_type in (chess.KNIGHT, chess.BISHOP, chess.ROOK, chess.QUEEN):
        for c in ([color] if color is not None else [chess.WHITE, chess.BLACK]):
            total += VALUES[piece_type] * len(board.pieces(piece_type, c))
    return total


def _loose(board, color):
    """Pieces of color that are attacked and either undefended or attacked by a cheaper piece."""
    out = []
    enemy = not color
    for sq in board.pieces(chess.QUEEN, color) | board.pieces(chess.ROOK, color) | board.pieces(chess.BISHOP, color) | board.pieces(chess.KNIGHT, color):
        attackers = board.attackers(enemy, sq)
        if not attackers:
            continue
        v = VALUES[board.piece_type_at(sq)]
        cheapest = min(VALUES[board.piece_type_at(a)] for a in attackers)
        if not board.is_attacked_by(color, sq) or cheapest < v:
            out.append(sq)
    return out


def _passed(board, color):
    out = []
    enemy = not color
    for sq in board.pieces(chess.PAWN, color):
        f, r = chess.square_file(sq), chess.square_rank(sq)
        ahead = range(r + 1, 8) if color == chess.WHITE else range(0, r)
        blocked = any(
            board.piece_at(chess.square(ff, rr)) == chess.Piece(chess.PAWN, enemy)
            for ff in (f - 1, f, f + 1) if 0 <= ff < 8 for rr in ahead
        )
        if not blocked:
            rel = r if color == chess.WHITE else 7 - r
            out.append(rel)
    return out


def _back_rank(board, color):
    ksq = board.king(color)
    if ksq is None:
        return False
    home = 0 if color == chess.WHITE else 7
    if chess.square_rank(ksq) != home:
        return False
    fwd = 1 if color == chess.WHITE else -1
    f = chess.square_file(ksq)
    for ff in (f - 1, f, f + 1):
        if 0 <= ff < 8:
            p = board.piece_at(chess.square(ff, home + fwd))
            if p is None or p.color != color:
                return False
    enemy = not color
    return bool(board.pieces(chess.ROOK, enemy) or board.pieces(chess.QUEEN, enemy))


def _shield_missing(board, color):
    """King on its side of the board with fewer than two pawns in front (queens on)."""
    enemy = not color
    if not board.pieces(chess.QUEEN, enemy):
        return False
    ksq = board.king(color)
    f, r = chess.square_file(ksq), chess.square_rank(ksq)
    fwd = 1 if color == chess.WHITE else -1
    if (r != 0 if color == chess.WHITE else r != 7) and abs(r - (0 if color == chess.WHITE else 7)) > 2:
        return False
    pawns = 0
    for ff in (f - 1, f, f + 1):
        for step in (1, 2):
            rr = r + fwd * step
            if 0 <= ff < 8 and 0 <= rr < 8 and board.piece_at(chess.square(ff, rr)) == chess.Piece(chess.PAWN, color):
                pawns += 1
                break
    return pawns <= 1


def themes_of(board: chess.Board, best: chess.Move, cp, mate) -> list[int]:
    """Themes of (position, best move). cp/mate: engine score for the side to move."""
    t = set()
    us = board.turn
    them = not us
    npm = _non_pawn_material(board)
    rooks_only = _non_pawn_material(board) == 5 * (len(board.pieces(chess.ROOK, chess.WHITE)) + len(board.pieces(chess.ROOK, chess.BLACK)))
    if npm == 0:
        t.add(IDX["King and pawn endgame"])
    elif rooks_only and npm <= 20:
        t.add(IDX["Rook endgame"])
    elif npm >= 26:
        t.add(IDX["Middlegame"])
    else:
        t.add(IDX["Endgame with pieces"])

    if mate is not None and mate > 0:
        t.add(IDX["Mating attack"])
        t.add(IDX["Pressing an edge"])
    elif cp is not None:
        if cp <= -80:
            t.add(IDX["Defending"])
        elif cp < 80:
            t.add(IDX["Roughly equal"])
        else:
            t.add(IDX["Pressing an edge"])

    mover = board.piece_at(best.from_square)
    captured = board.piece_at(best.to_square)
    if board.is_en_passant(best):
        captured = chess.Piece(chess.PAWN, them)
    gives_check = board.gives_check(best)
    if captured:
        t.add(IDX["Capture"])
    if gives_check:
        t.add(IDX["Check"])
    if not captured and not gives_check:
        t.add(IDX["Quiet move"])
    if best.promotion:
        t.add(IDX["Promotion"])

    mv = VALUES[mover.piece_type]
    cv = VALUES[captured.piece_type] if captured else 0
    if captured and mover.piece_type != chess.KING and abs(cv - mv) <= 0 and mover.piece_type != chess.PAWN:
        t.add(IDX["Exchange"])
    if captured and mover.piece_type == chess.PAWN and cv == 1:
        t.add(IDX["Exchange"])

    after = board.copy()
    after.push(best)
    dest = best.to_square
    attackers_after = after.attackers(them, dest)
    if mover.piece_type != chess.KING and attackers_after:
        cheapest = min(VALUES[after.piece_type_at(a)] for a in attackers_after)
        defended = after.is_attacked_by(us, dest)
        loss = (mv - cv) if (not defended or cheapest < mv) else 0
        if loss >= 2:
            t.add(IDX["Sacrifice"])

    # Fork: the moved piece attacks two or more enemy pieces that are worth more
    # than it, or are undefended
    if mover.piece_type != chess.KING or True:
        forked = 0
        for sq in after.attacks(dest):
            p = after.piece_at(sq)
            if p and p.color == them and p.piece_type != chess.PAWN:
                if VALUES[p.piece_type] > VALUES[after.piece_type_at(dest)] or not after.is_attacked_by(them, sq):
                    forked += 1
        if forked >= 2:
            t.add(IDX["Fork"])

    for color in (chess.WHITE, chess.BLACK):
        for sq in board.piece_map():
            p = board.piece_at(sq)
            if p.color == color and p.piece_type != chess.KING and board.is_pinned(color, sq):
                t.add(IDX["Pin"])
    if _loose(board, us) or _loose(board, them):
        t.add(IDX["Hanging piece"])
    if _back_rank(board, us) or _back_rank(board, them):
        t.add(IDX["Back rank"])
    if npm >= 14 and (_shield_missing(board, us) or _shield_missing(board, them)):
        t.add(IDX["King safety"])
    if any(r >= 4 for r in _passed(board, us) + _passed(board, them)):
        t.add(IDX["Passed pawn"])

    if mover.piece_type == chess.PAWN and not captured:
        # a push that now attacks an enemy pawn
        if any(
            after.piece_at(sq) == chess.Piece(chess.PAWN, them) for sq in after.attacks(dest)
        ):
            t.add(IDX["Pawn break"])
    elif mover.piece_type == chess.PAWN and captured and captured.piece_type == chess.PAWN:
        t.add(IDX["Pawn break"])

    if mover.piece_type in (chess.ROOK, chess.QUEEN):
        f = chess.square_file(dest)
        file_pawns = [
            after.piece_at(chess.square(f, r)) for r in range(8)
            if after.piece_at(chess.square(f, r)) and after.piece_at(chess.square(f, r)).piece_type == chess.PAWN
        ]
        if mover.piece_type == chess.ROOK and not any(p.color == us for p in file_pawns):
            t.add(IDX["Open file"])

    if mover.piece_type == chess.KING and npm <= 14 and not best.from_square == chess.E1 and not board.is_castling(best):
        t.add(IDX["King activity"])

    return sorted(t)
