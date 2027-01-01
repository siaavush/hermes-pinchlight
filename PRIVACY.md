# Privacy

You run Pinchlight yourself, on your own Hermes. Its authors run no server for it and receive none of your data. There is no telemetry.

| Data | Where it goes | How to delete it |
|---|---|---|
| Voice recordings | The speech-to-text provider set in Hermes. Pinchlight deletes its copy right after | Your provider's settings |
| Questions and answers | Your Hermes, the AI model and the text-to-speech provider you chose | Delete the chat in Hermes |
| Photos and clips you ask for | Hermes's media cache and the AI model you chose | Clear the media cache in Hermes |
| Images Hermes shows you | A copy in Pinchlight's data folder for 7 days (`image_days`) | Removed by itself, or delete the folder |
| Location | Your Hermes and the AI model, when a request needs it | Delete the chat in Hermes |
| Signed-in devices | Pinchlight's data folder: browser name, when added and last used. Each sign-in's browser is also in the gateway log | `hermes pinchlight sign-out` |
| Head movement | Stays on the glasses, to move the avatar's eyes | Not stored |

Your tunnel or proxy provider can see the traffic it decrypts. Each provider's own privacy policy applies to what it receives.
