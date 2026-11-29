# OpenClipper user guide

OpenClipper turns long videos into short clips: it transcribes the speech, suggests highlights, lets you cut, reframe and caption
a clip, writes titles, and renders an MP4 you download. Everything runs on your own machine. **Nothing is published anywhere**:
there is no YouTube or Instagram posting.

## 1. Sign in
The first person to open a new installation creates the administrator account in the setup wizard. Everyone else is invited by an
administrator (Users > Invite) and opens the link they are given. There is no public sign-up.

## 2. Projects and videos
- **Projects** hold videos and their clips. Make one, then add a video.
- **Upload** a file by dragging it onto the page, or paste a **link** (a direct video link; YouTube links work only if an
  administrator switched them on). You must tick the box saying you own the video or have permission to use it.
- A video is processed first: it is checked, a playable copy is made, and a waveform and thumbnail. Uploads of many gigabytes
  resume if your connection drops. The status shows *Ready* when it is done, or *Failed* with the reason and a *Retry*.

## 3. Transcribe
Open a video and press **Transcribe**. Speech recognition runs on this machine (no account needed). Pick a model: bigger is more
accurate and slower. You can edit the text; every edit makes a new version you can go back to. You can export SRT, VTT or text.

## 4. Find highlights
Press **Find highlights**, optionally say what you want ("surprising facts"). An AI model of your choice (the included local one, or
your own provider key under **AI**) *points at* parts of the transcript; the times and quoted text always come from your real
transcript, so a suggestion can never contain words that were not said. Each suggestion has a score. **The score is an AI relevance
rating, not a prediction of views.** Small local models are weak judges; see `docs/PROGRESS.md` for measurements. Accept or reject
suggestions, or press **Open in editor**.

## 5. The clip editor
- **Trim** with the timeline handles, the *Start here / End here* buttons (I and O), or by clicking a word. Arrow keys move one frame.
- **Shape**: 9:16, 1:1 or 16:9. Drag the crop box to choose what stays in frame; add *frame positions* to follow someone across the
  clip. Zoom is constant for the whole clip. If the video does not fill the frame it sits on a blurred or solid background.
- **Captions**: choose a template (Clean, Bold highlight, Karaoke, Pop, Boxed) and adjust font, size, colours and position. The
  preview in the browser is close to the render but not identical; **Make a quick preview** renders the real thing, small.
- **Sound**: gain and mute. Rendering levels the loudness to -14 LUFS.
- **Titles and text**: the AI writes a title, description and hashtags for generic, YouTube and Instagram, checked against each
  platform's limits (the limits are unverified, see `docs/DECISIONS.md` D-064). Anything you edit by hand is never overwritten unless
  you confirm.
- **Save as version**: every save is a new version; earlier ones are kept.
- **Render the final clip**: a real MP4 is made, then checked automatically (picture and sound present, size, length, loudness,
  black frames, silence, captions inside the frame). **A failed check is shown, not hidden, and does not stop you downloading**:
  you decide. The checks cannot tell you whether a clip is *good*.
- **Download the MP4** from the Renders tab.

## 6. Automation
Under a project, **Automation** runs the routine steps for new videos by itself (transcribe, highlights, clips, titles, render) and
then waits for your **approval**. Approving only records your decision. You can run a rule on one video by hand. Administrators can
pause everything at once and set spending limits. Details in `docs/DECISIONS.md` D-072 to D-081.

## 7. Claude
Make an **API token** and let Claude do the same steps through tools: see `docs/MCP.md`. A token acts as you, with the permissions
you tick, and every call it makes is recorded. Deleting a project through Claude always takes two steps.

## 8. Notifications
The bell shows problems that need you (a failed automation run, a full disk, a paused system). An administrator can also send
them to a webhook.

## 9. Live streams
Open a project, then **Live**. Create a session. For OBS, copy the **server** and **stream key** (shown once) into OBS under Settings,
Stream, Service "Custom", and set the keyframe interval to 2 seconds. When OBS starts streaming the page says **Live: recording**. If
the connection drops it waits (a minute by default) for you to come back. On the session page you can read the live transcript (a small,
fast model, so expect mistakes) and press **Last 30 seconds / Last minute / Last 5 minutes** (or any length up to 30 minutes) to make a
normal video in the project while the stream keeps going. The whole stream is **not** saved: only what you cut. The recording buffer
keeps the last 2 hours and is deleted a few hours after the stream ends. A live **link** is possible when an administrator has turned on
link downloads; it is **not verified against YouTube**, so treat it as experimental.

## 10. When files disappear
If an administrator turned on cleanup, old files move to a **trash** and are removed for good after a while. A video whose files
were removed says so on its page; its transcript and clip history stay. An administrator can restore files from **Storage** while
they are in the trash. Cleanup is **off** until an administrator switches it on.

## 11. Things this version does not do
No publishing or scheduling posts. No automatic face or speaker tracking, intro/outro, logo, music or translation. No sign-in for
Claude custom connectors (they need OAuth). No retention of transcripts or titles. See `docs/PROGRESS.md` for the full list.
