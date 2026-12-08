# Use Margin on your phone

Margin only answers on your own computer. To reach it from your phone, use
[Tailscale](https://tailscale.com/download), a free private network between
your devices.

1. Install Tailscale on the computer and the phone, and sign in to both with
   the same account.
2. On the computer, run:

   ```sh
   .venv/bin/python configure_phone.py
   ```

3. On the phone, open the `https://…ts.net` address it prints.

Only your Tailscale account can open that address. It is never on the public
internet. If Tailscale asks you to enable HTTPS, open the link it prints and
run the command again.

To turn phone access off:

```sh
.venv/bin/python configure_phone.py --off
```

## Keep Margin running

Your phone can only reach Margin while it is running on the computer. To start
it automatically when you log in, run this once:

```sh
.venv/bin/python install_background.py
```

## The iPhone app

The address above works in any phone browser, and you can add it to your home
screen. There is also a native iPhone app with lock-screen controls and
background downloads, which you build yourself in Xcode: see
[ios/README.md](../ios/README.md).
