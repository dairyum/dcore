# DCORE Studio

Use the prefix configured for your server. Examples below use a dot. Find all 53 commands under **AI & Images** in Discord help and on the dashboard.

Studio uses English for messages, AI answers, game prompts and card labels. OCR and transcription preserve the original wording. Speech reads the text you supply using a US English voice by default.

## Setup

Install the dependencies in requirements.txt in the bot environment. Give the bot access to message content and permission to view the channel, send messages and attach files. Both the bot and the caller need access to message history for replies and recent conversations.

Set the relevant variables in the bot's local .env file. Keep keys out of chat and version control. Restart the bot to load the extensions and configuration.

| Variable | Purpose or default |
| --- | --- |
| OPENCODE_API_KEY | Text and storytelling through the existing chat integration. Studio uses OpenAI if this key is absent. |
| POLLINATIONS_API_KEY | Existing image generator for imagine and non-contextual memes. Paid imagine models retain their configured fees. |
| OPENAI_API_KEY | Studio image generation and editing, PDF analysis, OCR, recognition, web search, transcription and fallback text generation. |
| REMOVE_BG_API_KEY | Background removal for removebg, sticker and emoji via remove.bg. |
| STUDIO_IMAGE_MODEL | gpt-image-2.6-flare |
| STUDIO_TEXT_MODEL | gpt-5-mini |
| STUDIO_TRANSCRIBE_MODEL | gpt-transcribe |
| STUDIO_VOICE | en-US-JennyNeural via the external edge-tts service |
| STUDIO_USER_LIMIT | 12 requests per user per UTC day |
| STUDIO_TOTAL_LIMIT | 100 requests per bot process per UTC day |

Daily limits use integers and reset at midnight UTC or when the process restarts. Attempts count even if the provider fails. Each story scene counts once. One request may make several API calls, such as generating text and an illustration. Set provider spending limits separately. Studio does not debit user wallets. The existing imagine and random meme commands use their own limits.

Results appear in the channel where you run the command. External providers receive the material needed for the task, which can include attachments, avatars, prompts and selected messages. Use content you have permission to share and avoid sensitive information. Studio does not record voice channels. Check AI answers against the linked sources.

## Cards and artwork

- `.wanted @Alex` and `.aura` combine local templates with a Discord avatar. Fictional stats and rewards change daily at midnight UTC.
- `.pixel 8`, `.pixel 16`, `.pixel 32` and `.upscale` run locally. Upscaling doubles the resolution and sharpens images up to 2,048 pixels per side.
- `.imagine [wide] [anime] lunar city` supports square, wide, tall, portrait, landscape and small sizes. Choose anime, photo, pixel, cinematic or watercolor.
- `.avatar medieval`, `.toy pilot` and `.multiverse` use an attached photo or your avatar. Multiverse shows five versions in one image. `.poster @Alex @Sam The Last Flight` accepts up to four avatars.
- Attach an image or reply to one with `.restore`, `.recolor gold and black`, `.remix watercolor`, `.removebg`, `.sticker`, `.ocr` or `.recognize`. Supported formats include PNG, JPEG, WebP and the first frame of a GIF, up to 16 megapixels.
- `.emoji sleepy cat`, `.banner Lunar Club` and `.logo NOVO Cup` generate PNG files. Emoji and sticker return 128 px and 320 px files respectively for manual upload.

## Conversations and files

- `.comic 6`, `.meme 4`, `.lore 10` and `.summarize 15` use up to 30 recent messages in the current channel. Studio skips bots and keeps the last 8,000 characters. You can also reply to one message. Running `.meme` on its own generates a random meme.
- `.ask What is WAX?` remembers the last four exchanges per user and channel for 30 minutes of inactivity. Use `.ask reset` to clear that context.
- `.explain`, `.rewrite professional: ...`, `.code`, `.prompt`, `.brainstorm` and `.announce` accept text. Code never executes your input. Announce posts an illustrated draft in the current channel.
- `.pdf What are the deadlines?` requires an attachment or a reply to the document for each question. `.search latest WAX release` requires linked sources.
- `.transcribe` accepts audio attachments and replies to voice messages. `.meeting` accepts authorized audio, pasted transcripts, TXT or Markdown files. `.voice Hello` returns an MP3 for up to 1,500 characters. Attachments are limited to 9.5 MB each and text files to 32 KB.

## Games

Only one game can run in a channel at a time.

- `.bomb` gives players 15 seconds to join with `+`. Two to eight players take turns solving sums against the clock.
- `.pixelguess` reveals five clues six seconds apart. Type your guess in English.
- `.story Mission to Mars` runs three 20-second votes followed by a finale. Type A or B to decide what happens next.

## Social cards and creative tools

- `.arrest @Alex` and `.superpower @Alex` create fictional game cards with random charges or powers. Omit the mention for your own card.
- `.passport` shows your lifetime mining achievement and a travel stamp. Earth, Moon, Mars and Galaxy ranks unlock at 0, 1, 100 and 1,000 mined blocks. This is a game collectible separate from the NFT passport.
- `.duelpic @Alex` pairs you with an opponent. Mention two players to stage their matchup.
- `.job space travel` invents an alternate career and illustrates your avatar in uniform.
- `.mockup baseball cap` uses an attached logo as an image reference. Check the generated lettering and proportions before printing.
- `.brandkit Lunar Racing` drafts a palette, font pairing, banner and three logo concepts on one sheet.
- `.serverkit multiplayer racing league` suggests a channel structure, roles, onboarding and permissions. It does not modify your server.

## Community tools

- `.compress` accepts still images and MP4, MOV, WebM or MKV files up to 40 MB. FFmpeg must be on PATH for video. Output is lossy WebP or MP4 under 9.5 MB. The original file remains untouched.
- `.palette` lists up to six HEX colors and approximate proportions, ignoring transparent pixels.
- `.docdiff` compares the extracted text of two attachments in upload order. Use TXT, MD, CSV, DOCX or selectable-text PDF files up to 40 pages and 60,000 characters per document. The result is posted in the same channel. Scanned pages and formatting changes are not compared.
- `.timezone 2027-04-15 18:00 | Europe/Madrid America/New_York Asia/Tokyo` converts from the first listed zone. Omit the time for the current time. Use IANA zone names.
- `.remind in 20 minutes to vote`, `.remind tomorrow at 5pm team call` and `.remind 2027-01-10T18:00 | tournament` schedule a DM. Times use UTC unless an ISO offset is supplied. The request itself is visible where you type it. Managers can use `.remind channel in 2 hours tournament`. The worker checks MongoDB every 15 seconds and retries Discord delivery failures twice, five minutes apart.
- `.short https://example.org 12h` creates a link with a destination preview. Use 1–99 hours or days, default 7 days. `.short stats CODE` counts confirmed redirects, not unique visitors. Both commands require Manage Server. Configure DASHBOARD_BASE_URL on the bot, serve /s/<code> over HTTPS on the dashboard and use the same database for both. Expired links stop working immediately. Stats are retained for about one extra day.
- `.faqbot add rules` with a document attachment publishes it for the whole server. Managers may replace it by name or use `.faqbot remove rules`. Only upload material approved for public answers and AI processing. Members can use `.faqbot list` and `.faqbot How can I join?`. The assistant retrieves up to six matching excerpts from up to 50 stored server documents and cites document names. It does not train a model or read unrelated channel history.
