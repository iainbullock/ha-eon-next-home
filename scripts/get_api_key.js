// Get your E.ON Next account API key for the E.ON Next Home integration.
//
// Sign in at https://www.eonnext.com/dashboard on a computer, open the
// browser console (F12, then Console), paste this whole script and press Enter.
//
// It reuses the sign-in your browser already has and only talks to E.ON
// Next's own API. If the account has no key it offers to create one. E.ON
// only shows a key in full once, when it's created, so if one already exists
// it tells you how it starts and offers to replace it.
(async () => {
  const API = "https://api.eonnext-kraken.energy/v1/graphql/";
  // The E.ON Next website's own public sign-in app ID. It's the same for every
  // customer and only tells us where the website saved your sign-in.
  const CLIENT_ID = "OrFeFacHUoXK2afczePYMLCRMXpwRxzW";

  const notExpired = (jwt) => {
    try {
      const b64 = jwt.split(".")[1].replace(/-/g, "+").replace(/_/g, "/");
      return JSON.parse(atob(b64)).exp * 1000 > Date.now() + 30000;
    } catch {
      return false;
    }
  };

  // Same order the E.ON Next website uses: its Kraken token, then the Auth0 id token.
  const candidates = [localStorage.getItem("jwtToken")];
  for (const key of Object.keys(localStorage)) {
    if (key.startsWith(`@@auth0spajs@@::${CLIENT_ID}`) && key.endsWith("@@user@@")) {
      try {
        candidates.push(JSON.parse(localStorage.getItem(key)).id_token);
      } catch {}
    }
  }
  const token = candidates.find((t) => t && notExpired(t));
  if (!token) {
    alert("No E.ON Next sign-in found. Sign in at www.eonnext.com/dashboard, reload the page, then run this again.");
    return;
  }

  const graphql = async (query) => {
    const res = await fetch(API, {
      method: "POST",
      headers: { Authorization: token, "Content-Type": "application/json" },
      body: JSON.stringify({ query }),
    });
    const body = await res.json();
    if (body.errors) throw new Error(body.errors.map((e) => e.message).join("; "));
    return body.data;
  };

  const show = async (key) => {
    let copied = false;
    try {
      await navigator.clipboard.writeText(key);
      copied = true;
    } catch {}
    const advice = [
      "Paste it into Home Assistant when E.ON Next Home asks for an API key.",
      "Save it in your password manager now: E.ON won't show it in full again,",
      "and anyone with it can read and change your account.",
    ];
    console.log(
      "\n\nYour E.ON Next API key:\n\n%c" + key + "%c\n\n" + advice.join("\n") + "\n\n",
      "font-size:1.4em;font-weight:bold;font-family:monospace;padding:4px 8px;border:1px solid",
      "",
    );
    prompt(
      (copied ? "Your API key has been copied to the clipboard. " : "Copy your API key from the box below. ") +
        "It's also shown in the console.\n\n" + advice.join(" "),
      key,
    );
  };

  try {
    const { viewer } = await graphql("{ viewer { liveSecretKey } }");
    const current = viewer.liveSecretKey;
    if (current && !current.includes("*")) {
      await show(current);
      return;
    }
    if (current) {
      // E.ON hides all but the start of an existing key, e.g. sk_live_AbCd*****
      const hint = current.replace(/\*+$/, "");
      const answer = prompt(
        `This account already has an API key starting ${hint}\n\n` +
          "E.ON only shows a key in full once, when it's created. If you saved it " +
          "(check your password manager for a key starting like this), press Cancel " +
          "and use that.\n\n" +
          "Otherwise you can replace it. The old key stops working straight away " +
          "everywhere it's used (Home Assistant, Predbat and so on).\n\n" +
          "To replace it, type REPLACE below and press OK. Press Cancel to keep it.",
      );
      if ((answer || "").trim().toUpperCase() !== "REPLACE") {
        console.log("Your existing API key was not changed.");
        return;
      }
    } else if (
      !confirm(
        "This account has no API key yet.\n\n" +
          "Press OK to create one now, or Cancel to stop without changing anything.",
      )
    ) {
      console.log("No API key created.");
      return;
    }
    const data = await graphql("mutation { regenerateSecretKey { key } }");
    await show(data.regenerateSecretKey.key);
  } catch (err) {
    alert(`E.ON Next returned an error: ${err.message}`);
  }
})();
