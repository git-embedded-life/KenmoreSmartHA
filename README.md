# Kenmore Smart for Home Assistant

A custom Home Assistant integration for **Kenmore Smart** washers and dryers (compatible with the built-in **Home Assistant Marketplace** introduced in Home Assistant 2026.11).

- **Native Config Flow UI** — sign in with email/password (optional reCAPTCHA token if required) or existing SmartCloud tokens.
- **Automatic token renewal** — refreshes `authToken` via `refreshauthenticationtoken` and exchanges for `scToken` via `multiprovidersignin` automatically, persisting updated tokens across restarts.
- **Reauthentication flow** — if your session ever expires, Home Assistant prompts you cleanly in the UI.
- **Zero extra PyPI dependencies** — uses Home Assistant's built-in `aiohttp` client session.

## Entities

Each washer and dryer appears as its own Home Assistant device with:

### Sensors
- **State** (`off`, `programming`, `running`, `paused`, `delay_start`, `complete`, `offline`) + full attributes
- **Cycle state** (`idle`, `load_sensing`, `pre_wash`, `wash`, `rinse`, `spin`, `soak`, `stay_fresh`, `drying`, `cooling`, `wrinkle_guard`, `complete`, `delayed`)
- **Cycle name** (e.g. `NORMAL`, `HEAVY_DUTY`, `DELICATES`, `TIME_DRY`)
- **Time remaining** (`duration`, in minutes, with `formatted` attribute `H:MM`)
- **Total cycles completed** *(diagnostic)*
- **Error code** *(diagnostic)*
- **Air flow status** *(dryer diagnostic)*

### Binary Sensors
- **Online** *(diagnostic, `connectivity`)*
- **Error** *(`problem`)*
- **Control lock** *(diagnostic)*
- **Remote start** *(diagnostic)*
- **Clean washer needed** *(washer, `problem`)*

## Install via Home Assistant Marketplace

1. Create a **public** GitHub repository from this `kenmore-smart-ha` folder at `https://github.com/git-embedded-life/kenmore-smart-ha` and create a release tagged `1.0.0` (matching `version` in `manifest.json`).
2. In Home Assistant, go to **Settings → Marketplace**.
3. Add your repository using **Add from link** (`https://github.com/git-embedded-life/kenmore-smart-ha`).
4. Install **Kenmore Smart** and restart Home Assistant.
5. Go to **Settings → Devices & Services → Add Integration → Kenmore Smart**.

### Manual Install (Alternative)

You can also copy `custom_components/kenmore_smart/` directly into your Home Assistant `/config/custom_components/kenmore_smart/` directory (e.g., via Terminal & SSH) and restart Home Assistant.

## Note on Initial Login & reCAPTCHA

Kenmore Smart's mobile login flow requires completing a reCAPTCHA challenge at `https://smartcloud.kenmoresmart.com/recaptcha/` before calling `account/v2/usermgt/authenticate`. If Home Assistant reports that a reCAPTCHA token is required during initial setup:

1. Open `https://smartcloud.kenmoresmart.com/recaptcha/` in your browser.
2. Open **DevTools → Console** and run:
   ```js
   window.android = { token: t => console.log("RECAPTCHA_TOKEN=" + t), error: e => console.error(e), isDarkMode: () => false };
   addTrackerButton('6LeaL1kUAAAAAGLeunb23TfieuR2wGGdg1wgS5yU');
   ```
3. Complete the checkbox/challenge yourself, copy the logged token value, and paste it into the **reCAPTCHA token** field right away (tokens are single-use and expire in ~2 minutes).

Once configured, Home Assistant refreshes tokens automatically via `account/v1/usermgt/refreshauthenticationtoken` (refresh token valid ~1 year) with **no** reCAPTCHA required.

## Options

After setup, click **Configure** on the integration entry to adjust:
- **Polling interval** (default `60` seconds, minimum `15` seconds)
- **Include non-laundry appliances** (disabled by default)
