# StackChan firmware updates over Wi-Fi

The tower builds, signs and publishes the firmware. StackChan installs it when you ask: **Setup > Firmware > Check for
Updates**. M5Stack's own updates stay blocked.

| File | Purpose |
| --- | --- |
| `publish_update.py` | checks the signed build and copies it to `~/stackchan-updates` |
| `update_server.py` | read-only file service on port 8096 (8091 is the test Becky) |
| `stackchan-updates.service` | systemd unit for the service |
| `sdkconfig.signing.template` | build options for signed images |
| `test_wifi_update.py` | `python3 -m unittest -v test_wifi_update` |

## Once

In every terminal that builds or signs: `. ~/esp/esp-idf/export.sh`

**1. Create the signing key.** Keep a copy off the tower. Without this key, updates need USB again. Never commit it.

```bash
mkdir -p -m 700 ~/.config/stackchan
espsecure generate-signing-key --version 2 --scheme rsa3072 ~/.config/stackchan/ota_signing_key.pem
chmod 600 ~/.config/stackchan/ota_signing_key.pem
```

**2. Turn signing on.** The options go at the end of `sdkconfig`, because its existing "is not set" line would win over
`sdkconfig.defaults.local`. The build prints warnings about the repeated option and then tidies the file.

```bash
cd ~/src/StackChan/firmware
cp -p sdkconfig ~/src/wifi-update-backup/sdkconfig.before-signing
sed "s#@HOME@#$HOME#" ../tools/wifi-update/sdkconfig.signing.template >> sdkconfig
idf.py build
grep -E '^CONFIG_SECURE_(BOOT|FLASH_ENC_ENABLED)=' sdkconfig   # must print nothing
espsecure verify-signature --version 2 --keyfile ~/.config/stackchan/ota_signing_key.pem build/stack-chan.bin
```

**3. Flash this build by USB, one last time.**

```bash
idf.py -p /dev/ttyACM0 flash   # use your port
```

**4. Start the file service** (the firewall is on, so it needs a rule).

```bash
mkdir -p ~/stackchan-updates
sudo cp ~/src/StackChan/tools/wifi-update/stackchan-updates.service /etc/systemd/system/
sudo systemctl daemon-reload && sudo systemctl enable --now stackchan-updates
sudo ufw allow from 192.168.50.0/24 to any port 8096 proto tcp
```

## Every update

```bash
cd ~/src/StackChan/firmware && idf.py build && python3 ../tools/wifi-update/publish_update.py
curl http://192.168.50.100:8096/manifest.json
```

Then on StackChan: Setup > Firmware > Check for Updates > Install.

The new version restarts once more after its first check. That check needs Wi-Fi and this service within 3 minutes;
otherwise, or if it crashes or hangs, the previous version comes back. So keep the tower on, and do not switch StackChan
off during the check: that also brings the previous version back.

If the connection stalls or drops, the download continues where it stopped ("Connection lost, continuing..."), up to
five times in a row, for at most 10 minutes. If it still fails, nothing has changed: just try again, closer to the
router. `journalctl -u stackchan-updates` shows the requests; one that continues has code 206.

Increase `PROJECT_VER` in `firmware/CMakeLists.txt` for each update: it is what Setup > Firmware shows.

After changing `update_server.py`: `sudo systemctl restart stackchan-updates`

## When USB is still needed

- changed assets (`generated_assets.bin`: fonts, emoji, wake word); the publish script warns about these
- a changed partition table or bootloader
- a new signing key (then publish once with `--allow-new-key`)
- a version that passes the check but breaks this update function

With signing on, StackChan refuses every update that is not signed with your key, including apps from the App Center.
Flashing by USB always works.
