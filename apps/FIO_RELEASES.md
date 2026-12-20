# Publishing Fío art

The app includes nine face strips and eleven full-body sheets. During foreground use the first compatible mobile build checks the public [catalog](https://confio.lat/graphql/fio/v1/manifest.json) on startup, on return after a minute and every 15 minutes. The phone uses native image caching and always has the original offline poses. A failed refresh keeps the active in-memory pack. On a fresh offline launch it uses the bundled originals.

## Release a variation

1. Render an RGBA PNG sheet. Use square cells 32–512 pixels wide, no more than 2048 pixels per side, 64 frames or 1,500,000 bytes. Face strips use one row and play forward and back. Body frames run in row order. Put a readable still in frame zero.
2. In the Confio repository use the Python environment with Pillow. Pick a slot from `assistant/fio_library/pack.json`. A new name is immutable. The command adds a variant and selects it for that slot. Settings omitted from the command inherit the active variant.
3. Verify the pack, review the animation, commit the library change and new PNG to Git, push to main, pull main on EC2 and verify the public manifest and PNG. Retain historical PNGs. Do not modify the bundled sheets or bundled.json for a server-only art release.

```sh
myvenv/bin/python -m assistant.fio_pack body.search sniff_v2 --image /path/to/sniff.png --cols 4 --rows 3 --ms 960 --cycles 4
myvenv/bin/python -m assistant.fio_pack face.listening ears_v2 --image /path/to/ears.png --cols 5 --ms 540 --cycles 3
myvenv/bin/python manage.py test assistant.test_fio_pack
```

To roll back, select an existing name without supplying a file and publish that catalog change through the same Git flow.

```sh
myvenv/bin/python -m assistant.fio_pack body.search original
```

Cloudflare fronts the existing confio.lat origin. The manifest has a one-minute TTL and the hash-addressed PNGs have a one-year immutable cache policy. The catalog carries data only. App code owns the event triggers, transaction truth, the microphone and reduced-motion behavior. New interactions outside those triggers can require a client release.

## Marketing

Confio-Marketing's Spanish and Brazilian assistant chat renderers pin the same release and record its ID and sheet hashes in the edit or assembly record. Finished or scheduled masters are never changed. These sprites animate the in-video app UI. The full Blender environments, camera and actors are authored separately.
