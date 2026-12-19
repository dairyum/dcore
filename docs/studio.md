# DCORE Studio

Use the prefix configured for your server. Examples below use a dot. Find all 38 commands under **AI & Images** in Discord help and on the dashboard.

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
