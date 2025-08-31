# main.py
from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.responses import HTMLResponse
import random

app = FastAPI()

FOOTBALLERS = [
  "Lionel Messi","Cristiano Ronaldo","Kylian Mbappé","Erling Haaland","Neymar Jr",
  "Kevin De Bruyne","Luka Modrić","Robert Lewandowski","Karim Benzema","Mohamed Salah",
  "Jude Bellingham","Vinícius Júnior","Harry Kane","Toni Kroos","Andrés Iniesta",
  "Xavi Hernández","Sergio Ramos","Virgil van Dijk","Manuel Neuer","Thibaut Courtois",
  "Sergio Busquets","David Silva","Mesut Özil","Ángel Di María","Thomas Müller",
  "Antoine Griezmann","Luis Suárez","Gareth Bale","Wayne Rooney","Didier Drogba",
  "Sergio Agüero","Zlatan Ibrahimović","Edinson Cavani","Pierre-Emerick Aubameyang",
  "Gonzalo Higuaín","Sadio Mané","Riyad Mahrez","Raheem Sterling","Bernardo Silva"
]

Category = {
    "Footballers": FOOTBALLERS[0:39]
}

# rooms structure:
# rooms[room_code] = {
#   "players": { username: websocket },
#   "impostor": username_or_None,
#   "word": chosen_word_or_None,
#   "votes": { voter: target, ... },
#   "phase": "lobby" | "discussion" | "voting" | "revealed"
# }
rooms: dict = {}

async def broadcast(room: str, message: dict):
    """Send message to all connected players in a room."""
    if room not in rooms:
        return
    for ws in list(rooms[room]["players"].values()):
        try:
            await ws.send_json(message)
        except:
            # ignore send errors for now
            pass

async def send_to_player(room: str, username: str, message: dict):
    """Send message to a single player (private role messages)."""
    ws = rooms.get(room, {}).get("players", {}).get(username)
    if ws:
        try:
            await ws.send_json(message)
        except:
            pass

def reset_room_state(room: str):
    """Reset game-specific state but keep connected players."""
    if room not in rooms:
        return
    rooms[room]["impostor"] = None
    rooms[room]["word"] = None
    rooms[room]["votes"] = {}
    rooms[room]["phase"] = "lobby"

async def broadcast_players(room: str):
    """Notify clients about current players and minimal state."""
    if room not in rooms:
        return
    player_list = list(rooms[room]["players"].keys())
    await broadcast(room, {
        "type": "players",
        "players": player_list,
        "phase": rooms[room]["phase"]
    })

@app.get("/")
async def index():
    # Serve the HTML file from disk (same directory)
    with open("football_impostor.html", "r", encoding="utf-8") as f:
        return HTMLResponse(f.read())

@app.websocket("/ws/{room}/{username}")
async def websocket_endpoint(ws: WebSocket, room: str, username: str):
    await ws.accept()

    # create room if needed
    if room not in rooms:
        rooms[room] = {
            "players": {},
            "impostor": None,
            "word": None,
            "votes": {},
            "phase": "lobby"
        }

    # name-uniqueness check
    if username in rooms[room]["players"]:
        await ws.send_json({"type":"error","message":"Name already taken in this room."})
        await ws.close()
        return

    # attach
    rooms[room]["players"][username] = ws

    # announce join and send players list
    await broadcast(room, {"type":"system", "message": f"{username} joined the room."})
    await broadcast_players(room)

    try:
        while True:
            data = await ws.receive_json()
            typ = data.get("type")

            # --- Chat ---
            if typ == "chat":
                text = data.get("message","")
                await broadcast(room, {"type":"chat", "from": username, "message": text})

            # --- START ---
            elif typ == "start":
                # only allow start from lobby
                if rooms[room]["phase"] != "lobby":
                    await send_to_player(room, username, {"type":"error","message":"Game already running."})
                    continue
                if len(rooms[room]["players"]) < 3:
                    await broadcast(room, {"type":"system", "message":"Need at least 3 players to start."})
                    continue

                # reset votes and set phase -> discussion
                rooms[room]["votes"] = {}
                rooms[room]["word"] = None
                rooms[room]["impostor"] = None

                # assign word + impostor
                word = random.choice(Category["Footballers"])
                impostor = random.choice(list(rooms[room]["players"].keys()))
                rooms[room]["word"] = word
                rooms[room]["impostor"] = impostor
                rooms[room]["phase"] = "discussion"

                # private roles
                for p in rooms[room]["players"].keys():
                    if p == impostor:
                        await send_to_player(room, p, {"type":"role", "role":"impostor", "message":"You are the impostor! You don't know the footballer."})
                    else:
                        await send_to_player(room, p, {"type":"role", "role":"player", "word": word, "message": f"Your footballer is {word}."})

                await broadcast(room, {"type":"game_started", "message":"Game started! Discuss now. When ready, vote."})
                await broadcast_players(room)

            # --- MOVE TO VOTING (optional: clients can request to start voting) ---
            elif typ == "start_voting":
                # only move to voting from discussion
                if rooms[room]["phase"] != "discussion":
                    await send_to_player(room, username, {"type":"error","message":"Cannot start voting right now."})
                    continue
                rooms[room]["phase"] = "voting"
                rooms[room]["votes"] = {}  # clear previous votes (safe)
                await broadcast(room, {"type":"system","message":"Voting started. Cast your vote."})
                await broadcast_players(room)

            # --- VOTE ---
            elif typ == "vote":
                # accept votes only in voting phase
                if rooms[room]["phase"] != "voting":
                    await send_to_player(room, username, {"type":"error","message":"Not currently accepting votes."})
                    continue

                target = data.get("target")
                if target not in rooms[room]["players"]:
                    await send_to_player(room, username, {"type":"error","message":"Invalid vote target."})
                    continue

                # register (overwrite if voter changes opinion)
                rooms[room]["votes"][username] = target
                await broadcast(room, {"type":"vote_update","from": username, "votes_count": len(rooms[room]["votes"])})
                await broadcast_players(room)

                # when everyone has voted -> resolve
                if len(rooms[room]["votes"]) >= len(rooms[room]["players"]):
                    # tally votes
                    tally = {}
                    for v in rooms[room]["votes"].values():
                        tally[v] = tally.get(v, 0) + 1

                    max_votes = max(tally.values())
                    candidates = [u for u,cnt in tally.items() if cnt == max_votes]

                    if len(candidates) > 1:
                        # tie -> reveal tie, do NOT auto-reset; wait for new_round
                        result = {
                            "type":"reveal",
                            "result":"tie",
                            "impostor": rooms[room]["impostor"],
                            "word": rooms[room]["word"],
                            "votes": rooms[room]["votes"],
                            "tally": tally
                        }
                    else:
                        chosen = candidates[0]
                        impostor = rooms[room]["impostor"]
                        if chosen == impostor:
                            result = {
                                "type":"reveal",
                                "result":"impostor_caught",
                                "impostor": impostor,
                                "word": rooms[room]["word"],
                                "chosen": chosen,
                                "votes": rooms[room]["votes"],
                                "tally": tally
                            }
                        else:
                            result = {
                                "type":"reveal",
                                "result":"wrong_accusation",
                                "impostor": rooms[room]["impostor"],
                                "word": rooms[room]["word"],
                                "chosen": chosen,
                                "votes": rooms[room]["votes"],
                                "tally": tally
                            }

                    # set to revealed and broadcast result
                    rooms[room]["phase"] = "revealed"
                    await broadcast(room, result)
                    await broadcast_players(room)
                    # DO NOT reset votes/word/impostor here. Wait for explicit new_round.
                    # This avoids race conditions and preserves reveal for clients.

            # --- NEW ROUND (explicit) ---
            elif typ == "new_round":
                # reset to lobby; clients can re-start
                reset_room_state(room)
                await broadcast(room, {"type":"reset","message":"Room reset to lobby. Start a new round when ready."})
                await broadcast_players(room)

            else:
                await send_to_player(room, username, {"type":"error","message":"Unknown command."})

    except WebSocketDisconnect:
        # cleanup on disconnect
        if room in rooms and username in rooms[room]["players"]:
            try:
                del rooms[room]["players"][username]
            except KeyError:
                pass

        # if room empty -> remove it
        if room in rooms:
            if not rooms[room]["players"]:
                del rooms[room]
            else:
                # if someone left mid-game, reset to lobby to avoid stale state
                reset_room_state(room)
                await broadcast(room, {"type":"system","message": f"{username} left. Resetting to lobby."})
                await broadcast_players(room)
