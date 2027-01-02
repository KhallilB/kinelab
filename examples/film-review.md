# Reopen a paused play

You can review a host-approved film in Studio, chat or the terminal. Keep the
trusted registry and approved media in a private directory. Each operator
needs their own trusted registry. The host controls access to these files.

For example, a local registry could grant one reviewer access to a turn.

```toml
schema = "projects-v1"
[projects.demo]
root = "films"
policy_version = "v1"
operator = "reviewer"
plays = ["turn"]
capabilities = ["motion", "feedback"]
```

The host supplies `turn.json` from `Film.model_dump_json()` and `turn.mp4`
in the approved directory. Supply the original MP4 for a source-only film
or the checked comparison movie for a paired film. Use Studio for rollouts.
Update the evidence revision when the tracks or their provenance change.
Remove `feedback` to disable saving and reading observations.

## Use the terminal

Run `kinelab film projects.toml demo open turn --json`. Use the returned
`review_ref` as `REF` below. Frame numbers start at zero.

```sh
kinelab film projects.toml demo cite turn "$REF" 15
kinelab film projects.toml demo pause turn "$REF" 15
kinelab film projects.toml demo current
```

A missing sample means there’s no label at that frame. Check the moment
and use its `pause_id` as `PAUSE`. A pause expires after 90 seconds without
an update. Save only words the reviewer confirmed.

```sh
kinelab film projects.toml demo save "$PAUSE" "The turn feels early." --confirm
kinelab film projects.toml demo notes turn --json
kinelab film projects.toml demo watch turn --review-ref "$REF" --frame 15
```

Open the temporary URL while the command runs. Press Ctrl+C to close it.
The project directory contains a separate SQLite journal per operator and
project. Observations are plain text. Terminal history can also retain them.

## Connect Studio and chat

A Python host can share the same registry and journal. Build the viewer with
`node studio/reach/build.mjs` using the Studio dependencies. With `examples`
on the Python path, supply trusted source and track readers.

```python
import asyncio
from pathlib import Path

from kinelab.film_cli import project_session
from kinelab.film_review import serve_films
from kinelab.film_studio import FilmStudio
from reach_view import render

with project_session(Path("projects.toml"), "demo") as session:
    session.studio = FilmStudio(render({"studio": True}), read_source, read_tracks)
    asyncio.run(
        serve_films(session.film, session.plays, session=session, project=session.project)
    )
```

Both readers receive the approved film. Return original MP4 bytes and two
synchronized tracks in meters with Y up. The host verifies provenance and
clock alignment. Frame `i` uses sample `(i + 1) // 2`. Each sample contains
the hip midpoint, neck, head, right then left shoulder–elbow–wrist chains,
right then left hip–knee–ankle chains and right then left toes.

Use `watch_play` in an Apps client or open its loopback URL in other clients.
Press Space to play or pause. Focus the timeline and use the arrow keys to
step. Without graphics, use the original video and Movement details.

Read `current_pause` after Studio confirms the pause. For text-only review,
use `pause_play` with the play ID, revision and frame. Check `cite_moment`.
After the reviewer confirms the words and moment, call `save_feedback` with
`pause_id`, `observation` and `confirm: true`. The Python equivalent is
`session.save_feedback(pause_id, observation)`.

After restarting, use `list_feedback` or `session.list_feedback("turn")`.
Pass the play ID, review reference and saved frame to `watch_play`. If access,
revision or pause changed, check saved notes and reopen the play. Never move
a rejected note to a new frame without asking the reviewer.

In Studio, choose **Load saved observations** to check access and list notes
for the current revision. Focus a note and press Enter to reopen its frame.
Reload to see new notes. Studio clears the list when you hide the page.

To recover a pause from another client, call `open_play` with the matching
play ID and review reference before `current_pause`. Saving checks the movie
again. If the file changed or disappeared, restore the approved movie and
check the moment before retrying.
