# Fío in Confío

[Open the interactive pose sheet](FioPreview.html) to compare the Spanish and Brazilian Portuguese examples, replay a motion, or check its static equivalent. The controls are for design review only.

![Fío](src/assistant/fio/idle.png)

## Identity

Fío is the AI assistant. Keep the accent in both languages. Use the florist film's clay dog, one upright ear on the viewer's left, a folded ear on the right, large eyes with two catchlights, a plain cream muzzle without whisker dots, freckles or dimples, a mint collar and a gold-rimmed C. Glasses appear for focused tasks. Keep human support, user photos and payment recipients visually distinct. Never offer a name, pet or color picker.

The source rig is in Confio-Marketing at `fio/estudio.py`. Preserve the materials, asymmetric ears and softbox lighting. Caramel #DF8B3E, ear #BB5827, almond #FFE7BC, mint #3CE2B1, deep teal #075556 and gold #FFBB37 are material inputs. Render with AgX on transparent film. Use the same angle and collar baseline across poses. Inspect at 26, 40, 76 and 140 points.

## States

| Signal | Pose | Timing |
| --- | --- | --- |
| idle | Open eyes and a relaxed smile | One tilt |
| listening | Head cocked, upright ear turns | During recording |
| thinking | Glasses on, eyes up and to the side | While waiting for a reply |
| talking | Mouth opens and closes | During speech playback |
| working | Glasses on, paws alternate | During a known operation |
| review | Both paws still, gaze lowered | One nod while waiting for approval |
| happy | Wink and wave | Two beats after confirmation or a friendly greeting |
| concerned | Raised brows, mouth closed | One tilt on error |
| muted | Eyes closed | Still while the microphone is muted |

## Implementation

Use `AssistantMascot` with an explicit mood derived from the current operation. Motion lives in `AssistantMascot.tsx`. `FioFace.tsx` clips one 256 px frame at a time from a local horizontal PNG strip. Multi-frame poses use five frames and reverse on the same clock as the head movement. Frame zero must always read on its own. Use `animated={false}` in message history. Respect the system motion preference and stop playback when the app goes into the background.

State text and accessible controls carry the meaning. The face is decorative. Preserve amounts, recipient, review buttons and errors. Never infer payment success from a timer or mark a send successful while its result is unknown. Speaking animation tracks speech activity only. Keep product names, wake words and consent boundaries independent of the avatar.

## Regression checks

Run the assistant Jest suites and review the pose sheet. Check the home greeting, voice call with mute, a payment awaiting confirmation, a WhatsApp draft, a Gmail draft and an error with reduced motion enabled. A legacy onboarding response containing a pet chip must still allow the person to continue without showing customization.
