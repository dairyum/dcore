# Community cinema and collaborative radio

All commands and room text are in English. Queues are stored in MongoDB, separately for each server and feature.

## Watch party

1. Join a Discord voice channel and run `/cinema start`.
2. Use the **Open watch room** button. Log in with Discord and stay in that voice channel.
3. Run `/cinema add url:<YouTube video>` or add a video in the room. Press **Join playback** to load YouTube; press **Play here** if your browser blocks autoplay.
4. Vote with `/cinema vote video:2`, the Discord dropdown, or the room’s Vote buttons. Each member has one vote, which can be changed. The highest vote total wins; ties follow arrival order. Votes reset when the next video starts and votes from departed members are removed.
5. The host can use `/cinema next`, `/cinema pause`, `/cinema resume`, `/cinema stop`, or the room controls. `/cinema queue` reopens the queue and room link.

The official YouTube iframe plays in each participant’s browser, synchronized to the server clock. Discord provides voice chat and controls; the bot does not screen-share video. Host actions reach browsers through two-second polling; the queue advances within the bot’s ten-second session update. Advertisements, browser autoplay policies and videos that prohibit embedding can interrupt an individual player. The host can skip unavailable videos. This is approximate watch-party synchronization, not frame-accurate playback.

## Collaborative radio

1. Join voice and run `/radio start`. The bot needs View Channel, Connect and Speak permissions.
2. Add tracks with `/radio add url:<YouTube video>`. `/radio queue` shows the playlist, active DJ and next rotation.
3. `/radio join` enters the DJ lineup; `/radio leave` exits it while remaining in voice. The host begins as the DJ. Turns rotate every hour, whether playback is paused or running. Members who leave voice leave the lineup. If no volunteers remain, the host takes over.
4. The current DJ and host can use `/radio choose track:2` to nominate the next queued track, `/radio next` to skip, and `/radio pause`, `/radio resume`, `/radio stop` for playback. Without a DJ pick, tracks follow playlist order.

The radio streams audio through FFmpeg; it does not save media files. YouTube access can fail or require changes to yt-dlp. Keep yt-dlp current. An unavailable track pauses with an error in `/radio queue`; use `/radio next` to skip it. A process restart ends voice playback and returns the current track to the saved queue; use `/radio start` to reconnect.

## Deployment and limits

- Install the updated `requirements.txt` (`discord.py[voice]>=2.7.1`, including current voice dependencies, plus yt-dlp).
- Install FFmpeg on the bot host. Put `ffmpeg` on PATH or set `FFMPEG_EXECUTABLE` to the full executable path. FFmpeg is required only for radio. The web player does not need a YouTube API key.
- Set `DASHBOARD_BASE_URL` to the public dashboard URL if different from the existing default. Rebuild the dashboard, then restart dashboard and bot. Command registration runs automatically.
- Both processes must share the same MongoDB database. The dashboard checks the bot’s refreshed voice membership; access expires after 45 seconds without updates. Membership changes can take up to ten seconds to reach the room.
- A server can run one cinema session and one radio session. Queues allow 50 items total and ten pending items per member; videos must have a known duration of one second to six hours. Live streams and playlists are unsupported.
- Empty voice channels end sessions automatically. The remaining queue is retained. If the host leaves, a remaining participant becomes the host. Room actions are bound to the current session so old browser tabs cannot control a later party.
- Commands have no new cooldowns; the existing owner exemption is preserved. Queue capacity limits apply to everyone.

YouTube player behavior follows the [official iframe API](https://developers.google.com/youtube/iframe_api_reference). Discord voice uses the [discord.py voice player](https://discordpy.readthedocs.io/en/stable/api.html#voice).
