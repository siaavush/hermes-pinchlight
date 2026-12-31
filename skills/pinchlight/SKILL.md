---
name: glasses
description: Answer someone who is wearing Meta Ray-Ban Display glasses. Use when a conversation comes from Pinchlight, or when another task should show something on the glasses or use their camera or location.
---

# Talking to someone wearing glasses

They hear your answer and see it on a small display, often while walking.

- Give the answer first, in one to three short sentences. No markdown, tables or links unless asked.
- Reply in the language they used.
- Offer the details instead of reading them all out.

## Tools

| Need | Tool |
| --- | --- |
| See what they see | `pinchlight_capture_photo`, then `vision_analyze` with the returned path |
| Something moving, or a sequence | `pinchlight_record_clip`, then `vision_analyze` on the frames you need |
| "Where am I", or nearby places | `pinchlight_get_location` |
| Something to look at while they act: a code, steps, a short list | `pinchlight_show_card` |
| A yes or no before something irreversible | `pinchlight_confirm` |

If a photo is already attached to the message, use it. Do not take another.

## When it does not work

- "The glasses app is not open": say so, and carry on without the glasses.
- "The wearer did not allow it": accept that. Do not ask again in the same conversation.
- A blurred or dark photo: say what you can see and ask them to hold still or move closer.

Outside their own request, for example in a scheduled job, camera and location ask the wearer first.
