"""
Short memory aids for cards: the opening's name and a few words on what a
move does, from simple rules over the board (no engine).
"""

import csv

import chess

from config import OPENINGS_DIR

PIECE_NAMES = {
    chess.PAWN: "pawn",
    chess.KNIGHT: "knight",
    chess.BISHOP: "bishop",
    chess.ROOK: "rook",
    chess.QUEEN: "queen",
    chess.KING: "king",
}
VALUES = {chess.PAWN: 1, chess.KNIGHT: 3, chess.BISHOP: 3, chess.ROOK: 5, chess.QUEEN: 9, chess.KING: 100}
CENTRE = {chess.D4, chess.E4, chess.D5, chess.E5}
MAX_PHRASES = 2


def position_key(board: chess.Board) -> str:
    return " ".join(board.fen().split()[:4])


def load_openings() -> dict[str, str]:
    """position key -> opening name (Lichess chess-openings, a.tsv ... e.tsv)"""
    names = {}
    for path in sorted(OPENINGS_DIR.glob("?.tsv")):
        with open(path, encoding="utf-8") as f:
            for row in csv.DictReader(f, delimiter="\t"):
                board = chess.Board()
                for token in row["pgn"].split():
                    if not token[0].isdigit():
                        board.push_san(token)
                # Several names can reach one position: keep the shortest line's
                key = position_key(board)
                plies = board.ply()
                if key not in names or plies < names[key][1]:
                    names[key] = (row["name"], plies)
    return {k: name for k, (name, _) in names.items()}


def opening_name(openings: dict[str, str], line: list[str], extra: str | None = None) -> str | None:
    """Name of the deepest named position along line (then the extra move)."""
    board = chess.Board()
    name = openings.get(position_key(board))
    for san in line + ([extra] if extra else []):
        board.push_san(san)
        name = openings.get(position_key(board), name)
    return name


def _hanging(board: chess.Board, square: int) -> bool:
    """A piece that is attacked and either undefended or attacked by a cheaper piece."""
    piece = board.piece_at(square)
    if piece is None or piece.piece_type == chess.KING:
        return False
    attackers = board.attackers(not piece.color, square)
    if not attackers:
        return False
    if not board.attackers(piece.color, square):
        return True
    cheapest = min(VALUES[board.piece_type_at(a)] for a in attackers)
    return cheapest < VALUES[piece.piece_type]


def _target(board: chess.Board, square: int) -> str:
    piece = board.piece_at(square)
    name = chess.square_name(square)
    return name if piece.piece_type == chess.PAWN else f"the {PIECE_NAMES[piece.piece_type]} on {name}"


def describe(board: chess.Board, move: chess.Move, recapture_square: int | None = None) -> str:
    """
    A few words on what move does in board, e.g. "develops the knight and
    attacks e5". recapture_square: where the move that led to board
    captured, if it did.
    """
    me = board.turn
    piece = board.piece_at(move.from_square)
    kind = piece.piece_type
    phrases = []

    if board.is_castling(move):
        phrases.append("castles")
    elif board.is_capture(move):
        if move.to_square == recapture_square:
            phrases.append("recaptures")
        else:
            victim = board.piece_type_at(move.to_square) or chess.PAWN
            phrases.append(f"takes the {PIECE_NAMES[victim]}")

    # Pieces of ours that were hanging and are safe after the move
    hanging_before = [s for s in board.pieces(chess.PAWN, me) | board.pieces(chess.KNIGHT, me)
                      | board.pieces(chess.BISHOP, me) | board.pieces(chess.ROOK, me)
                      | board.pieces(chess.QUEEN, me) if _hanging(board, s)]

    after = board.copy(stack=False)
    after.push(move)

    if after.is_check():
        phrases.append("gives check")
    for s in hanging_before:
        if s == move.from_square:
            if not _hanging(after, move.to_square) and not board.is_capture(move):
                phrases.append(f"saves the {PIECE_NAMES[kind]}")
        elif after.piece_at(s) and not _hanging(after, s):
            phrases.append(f"defends {_target(after, s)}")

    # New attacks by the moved piece on something worth taking
    if not after.is_check():
        before_attacks = board.attacks(move.from_square)
        for s in after.attacks(move.to_square):
            target = after.piece_at(s)
            if (target and target.color != me and target.piece_type != chess.KING
                    and s not in before_attacks and _hanging(after, s)):
                phrases.append(f"attacks {_target(after, s)}")
                break

    # Pins against the king
    for s in chess.SQUARES:
        target = after.piece_at(s)
        if (target and target.color != me and target.piece_type != chess.KING
                and after.is_pinned(not me, s) and not board.is_pinned(not me, s)):
            phrases.append(f"pins {_target(after, s)}")
            break

    home = chess.BB_RANK_1 if me == chess.WHITE else chess.BB_RANK_8
    if kind in (chess.KNIGHT, chess.BISHOP) and chess.BB_SQUARES[move.from_square] & home:
        phrases.append(f"develops the {PIECE_NAMES[kind]}")

    if kind == chess.PAWN:
        if move.to_square in CENTRE and not board.is_capture(move):
            phrases.append("takes the centre")
        else:
            hits = [s for s in after.attacks(move.to_square)
                    if s in CENTRE and after.piece_type_at(s) and after.color_at(s) != me]
            if hits:
                phrases.append(f"strikes at {chess.square_name(hits[0])}")
        # Pawn moves that open a diagonal for an undeveloped bishop
        rank = 0 if me == chess.WHITE else 7
        for file in (2, 5):
            bishop_sq = chess.square(file, rank)
            if (board.piece_type_at(bishop_sq) == chess.BISHOP and board.color_at(bishop_sq) == me
                    and len(after.attacks(bishop_sq)) > len(board.attacks(bishop_sq))):
                fianchetto = (chess.square_file(move.to_square) in (1, 6)
                              and abs(chess.square_rank(move.to_square) - rank) == 2)
                phrases.append("prepares the fianchetto" if fianchetto else "frees the bishop")
                break

    # The last piece out of the way of castling
    if not board.is_castling(move):
        for side, between in ((chess.BB_FILE_F | chess.BB_FILE_G, "kingside"),
                              (chess.BB_FILE_B | chess.BB_FILE_C | chess.BB_FILE_D, "queenside")):
            gap = side & home
            right = after.has_kingside_castling_rights(me) if between == "kingside" else after.has_queenside_castling_rights(me)
            if right and not (after.occupied & gap) and (board.occupied & gap):
                phrases.append("prepares castling")
                break

    unique = list(dict.fromkeys(phrases))[:MAX_PHRASES]
    if not unique:
        return ""
    return unique[0] if len(unique) == 1 else f"{unique[0]} and {unique[1]}"
