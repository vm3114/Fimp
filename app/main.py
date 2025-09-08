from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.responses import HTMLResponse
import random

app = FastAPI()

FOOTBALLERS = [
    "Lionel Messi","Cristiano Ronaldo","Kylian Mbappé","Erling Haaland","Neymar Jr",
    "Kevin De Bruyne","Luka Modrić","Robert Lewandowski","Karim Benzema","Mohamed Salah",
    "Jude Bellingham","Vinícius Júnior","Harry Kane","Toni Kroos","Andrés Iniesta",
    "Xavi","Sergio Ramos","Virgil van Dijk","Manuel Neuer","Thibaut Courtois",
    "Sergio Busquets","David Silva","Mesut Özil","Ángel Di María","Thomas Müller",
    "Antoine Griezmann","Luis Suárez","Gareth Bale","Wayne Rooney","Didier Drogba",
    "Sergio Agüero","Zlatan Ibrahimović","Edinson Cavani",
    "Gonzalo Higuaín","Sadio Mané","Riyad Mahrez","Raheem Sterling","Bernardo Silva"
]

Category = {
    "Footballers": FOOTBALLERS
}

# rooms structure:
# rooms[room_code] = {
#   "players": { username: websocket },
#   "host": username,
#   "impostor": username_or_None,
#   "word": chosen_word_or_None,
#   "votes": { voter: target, ... },
#   "phase": "lobby" | "discussion" | "voting" | "revealed"
# }
rooms: dict = {}

async def broadcast(room: str, message: dict):
    if room not in rooms:
        return
    for ws in list(rooms[room]["players"].values()):
        try:
            await ws.send_json(message)
        except:
            pass

async def send_to_player(room: str, username: str, message: dict):
    ws = rooms.get(room, {}).get("players", {}).get(username)
    if ws:
        try:
            await ws.send_json(message)
        except:
            pass

def reset_room_state(room: str):
    if room not in rooms:
        return
    rooms[room]["impostor"] = None
    rooms[room]["word"] = None
    rooms[room]["votes"] = {}
    rooms[room]["phase"] = "lobby"

async def broadcast_players(room: str):
    if room not in rooms:
        return
    player_list = list(rooms[room]["players"].keys())
    await broadcast(room, {
        "type": "players",
        "players": player_list,
        "phase": rooms[room]["phase"],
        "host": rooms[room]["host"]
    })

@app.get("/")
async def index():
    with open("football_impostor.html", "r", encoding="utf-8") as f:
        return HTMLResponse(f.read())

@app.websocket("/ws/{room}/{username}")
async def websocket_endpoint(ws: WebSocket, room: str, username: str):
    await ws.accept()

    if room not in rooms:
        rooms[room] = {
            "players": {},
            "host": username,
            "impostor": None,
            "word": None,
            "votes": {},
            "phase": "lobby"
        }

    if username in rooms[room]["players"]:
        await ws.send_json({"type":"error","message":"Name already taken in this room."})
        await ws.close()
        return

    rooms[room]["players"][username] = ws

    await broadcast(room, {"type":"system", "message": f"{username} joined the room."})
    await broadcast_players(room)

    try:
        while True:
            data = await ws.receive_json()
            typ = data.get("type")

            if typ == "chat":
                text = data.get("message","")
                await broadcast(room, {"type":"chat", "from": username, "message": text})

            elif typ == "start":
                if username != rooms[room]["host"]:
                    await send_to_player(room, username, {"type":"error","message":"Only host can start the game."})
                    continue
                if rooms[room]["phase"] != "lobby":
                    await send_to_player(room, username, {"type":"error","message":"Game already running."})
                    continue
                if len(rooms[room]["players"]) < 3:
                    await broadcast(room, {"type":"system", "message":"Need at least 3 players to start."})
                    continue

                word = random.choice(Category["Footballers"])
                impostor = random.choice(list(rooms[room]["players"].keys()))
                rooms[room]["word"] = word
                rooms[room]["impostor"] = impostor
                rooms[room]["phase"] = "discussion"
                rooms[room]["votes"] = {}

                for p in rooms[room]["players"].keys():
                    if p == impostor:
                        await send_to_player(room, p, {"type":"role","role":"impostor","message":"You are the impostor! You don't know the footballer."})
                    else:
                        await send_to_player(room, p, {"type":"role","role":"player","word": word,"message":f"Your footballer is {word}."})

                await broadcast(room, {"type":"game_started","message":"Game started! Discuss now. When ready, vote."})
                await broadcast_players(room)

            elif typ == "start_voting":
                if username != rooms[room]["host"]:
                    await send_to_player(room, username, {"type":"error","message":"Only host can start voting."})
                    continue
                if rooms[room]["phase"] != "discussion":
                    await send_to_player(room, username, {"type":"error","message":"Cannot start voting right now."})
                    continue
                rooms[room]["phase"] = "voting"
                rooms[room]["votes"] = {}
                await broadcast(room, {"type":"system","message":"Voting started. Cast your vote."})
                await broadcast_players(room)

            elif typ == "vote":
                if rooms[room]["phase"] != "voting":
                    await send_to_player(room, username, {"type":"error","message":"Not currently accepting votes."})
                    continue

                target = data.get("target")
                if target not in rooms[room]["players"]:
                    await send_to_player(room, username, {"type":"error","message":"Invalid vote target."})
                    continue

                rooms[room]["votes"][username] = target
                await broadcast(room, {"type":"vote_update","from": username,"votes_count": len(rooms[room]["votes"])})
                await broadcast_players(room)

                if len(rooms[room]["votes"]) >= len(rooms[room]["players"]):
                    tally = {}
                    for v in rooms[room]["votes"].values():
                        tally[v] = tally.get(v, 0) + 1
                    max_votes = max(tally.values())
                    candidates = [u for u,cnt in tally.items() if cnt == max_votes]

                    if len(candidates) > 1:
                        result = {"type":"reveal","result":"tie","impostor": rooms[room]["impostor"],"votes": rooms[room]["votes"],"tally": tally}
                    else:
                        chosen = candidates[0]
                        impostor = rooms[room]["impostor"]
                        if chosen == impostor:
                            result = {"type":"reveal","result":"impostor_caught","impostor": impostor,"chosen": chosen,"votes": rooms[room]["votes"],"tally": tally}
                        else:
                            result = {"type":"reveal","result":"wrong_accusation","impostor": impostor,"chosen": chosen,"votes": rooms[room]["votes"],"tally": tally}

                    rooms[room]["phase"] = "revealed"
                    await broadcast(room, result)
                    await broadcast_players(room)

            elif typ == "new_round":
                if username != rooms[room]["host"]:
                    await send_to_player(room, username, {"type":"error","message":"Only host can reset the room."})
                    continue
                reset_room_state(room)
                await broadcast(room, {"type":"reset","message":"Room reset to lobby. Start a new round when ready."})
                await broadcast_players(room)

            elif typ == "transfer_host":
                if username != rooms[room]["host"]:
                    await send_to_player(room, username, {"type":"error","message":"Only current host can transfer host role."})
                    continue
                new_host = data.get("target")
                if new_host not in rooms[room]["players"]:
                    await send_to_player(room, username, {"type":"error","message":"Invalid host target."})
                    continue
                rooms[room]["host"] = new_host
                await broadcast(room, {"type":"system","message":f"{new_host} is now the host."})
                await broadcast_players(room)

            else:
                await send_to_player(room, username, {"type":"error","message":"Unknown command."})

    except WebSocketDisconnect:
        if room in rooms and username in rooms[room]["players"]:
            del rooms[room]["players"][username]

        if room in rooms:
            if not rooms[room]["players"]:
                del rooms[room]
            else:
                if username == rooms[room]["host"]:
                    rooms[room]["host"] = next(iter(rooms[room]["players"].keys()))
                    await broadcast(room, {"type":"system","message":f"{rooms[room]['host']} is the new host."})
                reset_room_state(room)
                await broadcast(room, {"type":"system","message": f"{username} left. Resetting to lobby."})
                await broadcast_players(room)
