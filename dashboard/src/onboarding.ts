import {
  consumeOAuthCallbackHash,
  ensureFreshAccessToken,
  loginWithEmail,
  loginWithGoogle,
  registerWithEmail,
} from "./auth.ts";
import {
  initEip6963Discovery,
  requestWalletAccount,
  signOwnershipNonce,
} from "./wallet_connector.ts";
import type { DiscoveredWallet } from "./wallet_connector.ts";

(function bootOnboarding(): void {
  consumeOAuthCallbackHash();

  const tabUp = document.getElementById("ob-tab-signup");
  const tabIn = document.getElementById("ob-tab-signin");
  const formUp = document.getElementById("ob-signup-form") as HTMLFormElement | null;
  const formIn = document.getElementById("ob-signin-form") as HTMLFormElement | null;
  const walletListEl = document.getElementById("ob-wallet-list");
  const walletBadgeEl = document.getElementById("ob-wallet-badge");
  const switchWalletBtn = document.getElementById("ob-switch-wallet-btn");
  const pwInput = document.getElementById("ob-password-signup") as HTMLInputElement | null;
  const pwConfirm = document.getElementById("ob-password-confirm") as HTMLInputElement | null;
  const pwFill = document.getElementById("ob-pw-fill");
  const pwMismatch = document.getElementById("ob-pw-mismatch");
  const submitUpBtn = document.getElementById("ob-signup-submit") as HTMLButtonElement | null;
  const statusUp = document.getElementById("ob-signup-status");
  const statusIn = document.getElementById("ob-signin-status");
  const googleBtn = document.getElementById("ob-google-btn");

  const linkPanel = document.getElementById("ob-link-wallet-panel");
  const authTabsEl = document.querySelector(".auth-mode-tabs") as HTMLElement | null;
  const linkEmailPill = document.getElementById("ob-auth-email-pill");
  const linkWalletList = document.getElementById("ob-link-wallet-list");
  const linkWalletBadge = document.getElementById("ob-link-wallet-badge");
  const linkSubmitBtn = document.getElementById("ob-link-wallet-submit") as HTMLButtonElement | null;
  const linkStatus = document.getElementById("ob-link-status");
  const signoutBtn = document.getElementById("ob-signout-btn");

  const params = new URLSearchParams(window.location.search);
  const nextRoute = params.has("plan") ? `/app/billing?plan=${encodeURIComponent(params.get("plan") || "pro")}` : "/app";

  let activeAuthToken = "";
  let linkWalletProvider: DiscoveredWallet | null = null;
  let linkWalletAddress = "";

  const buildWalletIconHtml = (w: DiscoveredWallet): string => {
    if (w.icon && (w.icon.startsWith("data:image/") || w.icon.startsWith("https://"))) {
      return `<img src="${w.icon}" alt="" width="20" height="20" style="width:20px;height:20px;border-radius:4px;object-fit:contain;flex-shrink:0" />`;
    }
    const nm = w.name.toLowerCase();
    const badge = nm.includes("metamask")
      ? "🦊"
      : nm.includes("rabby")
        ? "🐰"
        : nm.includes("phantom")
          ? "👻"
          : nm.includes("coinbase")
            ? "🔵"
            : nm.includes("okx")
              ? "⚫"
              : nm.includes("trust")
                ? "🛡️"
                : nm.includes("brave")
                  ? "🦁"
                  : "◈";
    return `<span aria-hidden="true" style="font-size:15px;line-height:1;flex-shrink:0">${badge}</span>`;
  };

  const showLinkWalletMode = (emailText: string, token: string): void => {
    activeAuthToken = token;
    if (authTabsEl) authTabsEl.hidden = true;
    if (formUp) formUp.hidden = true;
    if (formIn) formIn.hidden = true;
    if (linkPanel) linkPanel.hidden = false;
    if (linkEmailPill) linkEmailPill.textContent = `Signed In: ${emailText || "MERIDIX Trader"}`;
    if (linkWalletList) {
      const renderLinkWallets = (wallets: DiscoveredWallet[]): void => {
        if (!wallets.length) {
          linkWalletList.innerHTML = `<div class="panel-meta">No browser EVM wallet detected. Install MetaMask, Rabby, or OKX Wallet, then reload.</div>`;
          return;
        }
        linkWalletList.innerHTML = wallets
          .map(
            (w) =>
              `<button type="button" class="btn-action" data-link-id="${w.id}" style="display:inline-flex;align-items:center;justify-content:center;gap:8px">${buildWalletIconHtml(w)}<span>${w.name}</span></button>`
          )
          .join("");
        linkWalletList.querySelectorAll<HTMLButtonElement>("[data-link-id]").forEach((btn) => {
          btn.addEventListener("click", () => {
            const w = wallets.find((x) => x.id === btn.dataset.linkId);
            if (!w) return;
            void (async () => {
              try {
                if (linkStatus) linkStatus.textContent = `Connecting ${w.name}...`;
                const addr = await requestWalletAccount(w.provider, false);
                linkWalletProvider = w;
                linkWalletAddress = addr;
                if (linkWalletBadge) {
                  linkWalletBadge.hidden = false;
                  linkWalletBadge.textContent = `✓ ${addr.slice(0, 6)}...${addr.slice(-4)} (${w.name})`;
                }
                if (linkSubmitBtn) linkSubmitBtn.disabled = false;
                if (linkStatus) linkStatus.textContent = "Wallet connected! Click 'Sign Ownership Proof & Link Wallet' below.";
              } catch (err: unknown) {
                if (linkStatus) linkStatus.textContent = String(err instanceof Error ? err.message : err);
              }
            })();
          });
        });
      };
      renderLinkWallets(initEip6963Discovery(renderLinkWallets));
    }
  };

  if (linkSubmitBtn) {
    linkSubmitBtn.addEventListener("click", () => {
      if (!linkWalletProvider || !linkWalletAddress || !activeAuthToken) return;
      void (async () => {
        try {
          if (linkStatus) linkStatus.textContent = "1/2 Requesting ownership nonce...";
          const nRes = await fetch(`/api/v1/meridix/wallet/nonce?address=${encodeURIComponent(linkWalletAddress)}`, {
            headers: { Authorization: `Bearer ${activeAuthToken}` },
          });
          if (!nRes.ok) throw new Error(`Nonce failed (HTTP ${nRes.status})`);
          const nd = (await nRes.json()) as { nonce_id: string; nonce_message: string };
          if (linkStatus) linkStatus.textContent = "2/2 Approve ownership signature (zero gas) in your wallet...";
          const sig = await signOwnershipNonce(linkWalletProvider!.provider, linkWalletAddress, nd.nonce_message);
          const cRes = await fetch("/api/v1/meridix/wallet/connect", {
            method: "POST",
            headers: { "Content-Type": "application/json", Authorization: `Bearer ${activeAuthToken}` },
            body: JSON.stringify({
              user_main_address: linkWalletAddress,
              network: "HYPERLIQUID_TESTNET",
              nonce_id: nd.nonce_id,
              nonce_message: nd.nonce_message,
              signature: sig,
            }),
          });
          if (!cRes.ok) throw new Error(`Wallet link failed (HTTP ${cRes.status})`);
          if (linkStatus) linkStatus.textContent = "Wallet linked! Redirecting to terminal...";
          window.location.href = nextRoute;
        } catch (err: unknown) {
          if (linkStatus) linkStatus.textContent = String(err instanceof Error ? err.message : err);
        }
      })();
    });
  }

  if (signoutBtn) {
    signoutBtn.addEventListener("click", () => {
      try {
        window.localStorage.removeItem("meridix_access_token");
        window.localStorage.removeItem("meridix_refresh_token");
        window.localStorage.removeItem("meridix_expires_at");
      } catch {
        /* ignore */
      }
      window.location.reload();
    });
  }

  // If already authenticated: show Connect Wallet panel (or redirect if wallet already linked)
  void (async () => {
    const token = await ensureFreshAccessToken();
    if (!token) return;
    try {
      const meRes = await fetch("/api/v1/meridix/me", { headers: { Authorization: `Bearer ${token}` } });
      if (meRes.ok) {
        const me = (await meRes.json()) as { email?: string; wallet_connected?: boolean };
        if (me.wallet_connected) {
          window.location.replace(nextRoute);
        } else {
          showLinkWalletMode(me.email || "MERIDIX Trader", token);
        }
      }
    } catch {
      // Stay on onboarding if offline
    }
  })();

  const setMode = (mode: "signup" | "signin"): void => {
    if (tabUp) tabUp.setAttribute("aria-selected", String(mode === "signup"));
    if (tabIn) tabIn.setAttribute("aria-selected", String(mode === "signin"));
    if (formUp) formUp.hidden = mode !== "signup";
    if (formIn) formIn.hidden = mode !== "signin";
  };
  if (tabUp) tabUp.addEventListener("click", () => setMode("signup"));
  if (tabIn) tabIn.addEventListener("click", () => setMode("signin"));

  // Real-time password strength + confirm password validation
  const validatePasswords = (): boolean => {
    const p1 = pwInput?.value ?? "";
    const p2 = pwConfirm?.value ?? "";
    let score = 0;
    if (p1.length >= 8) score += 35;
    if (/[A-Z]/.test(p1)) score += 20;
    if (/[0-9]/.test(p1)) score += 20;
    if (/[^A-Za-z0-9]/.test(p1)) score += 25;
    if (pwFill) pwFill.style.width = `${score}%`;

    const mismatch = p2.length > 0 && p1 !== p2;
    if (pwMismatch) pwMismatch.hidden = !mismatch;
    if (submitUpBtn) submitUpBtn.disabled = mismatch || (p1.length > 0 && p1.length < 8);
    return !mismatch && p1.length >= 8;
  };
  if (pwInput) pwInput.addEventListener("input", validatePasswords);
  if (pwConfirm) pwConfirm.addEventListener("input", validatePasswords);

  // EIP-6963 Multi-Wallet Discovery
  let selectedWallet: DiscoveredWallet | null = null;
  let connectedAddress = "";

  const setConnectedWalletUI = (addr: string, walletName: string): void => {
    connectedAddress = addr;
    if (walletBadgeEl) {
      walletBadgeEl.hidden = false;
      walletBadgeEl.textContent = `✓ ${addr.slice(0, 6)}...${addr.slice(-4)} Connected (${walletName})`;
    }
    if (switchWalletBtn) switchWalletBtn.hidden = false;
  };

  if (switchWalletBtn) {
    switchWalletBtn.addEventListener("click", () => {
      void (async () => {
        if (!selectedWallet) return;
        try {
          if (statusUp) statusUp.textContent = `Opening ${selectedWallet.name} account picker...`;
          const addr = await requestWalletAccount(selectedWallet.provider, true);
          setConnectedWalletUI(addr, selectedWallet.name);
          if (statusUp) statusUp.textContent = "Account switched! Complete your email & password below.";
        } catch (err: unknown) {
          if (statusUp) statusUp.textContent = String(err instanceof Error ? err.message : err);
        }
      })();
    });
  }

  const renderWallets = (wallets: DiscoveredWallet[]): void => {
    if (!walletListEl) return;
    walletListEl.innerHTML = "";
    if (!wallets.length) {
      const msg = document.createElement("span");
      msg.className = "panel-meta";
      msg.textContent = "No browser wallet found. Install MetaMask, Rabby, or Phantom.";
      walletListEl.appendChild(msg);
      return;
    }
    wallets.forEach((w) => {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "wallet-provider-btn";
      btn.setAttribute("aria-pressed", String(selectedWallet?.id === w.id));
      if (w.icon) {
        const img = document.createElement("img");
        img.src = w.icon;
        img.alt = "";
        img.className = "wallet-provider-icon";
        btn.appendChild(img);
      }
      const sp = document.createElement("span");
      sp.textContent = w.name;
      btn.appendChild(sp);
      btn.addEventListener("click", () => {
        void (async () => {
          try {
            const alreadySelected = selectedWallet?.id === w.id && Boolean(connectedAddress);
            selectedWallet = w;
            renderWallets(wallets);
            if (statusUp) statusUp.textContent = `Connecting ${w.name}...`;
            const addr = await requestWalletAccount(w.provider, alreadySelected);
            setConnectedWalletUI(addr, w.name);
            if (w.provider.on) {
              w.provider.on("accountsChanged", (accs: unknown) => {
                if (Array.isArray(accs) && typeof accs[0] === "string" && accs[0].startsWith("0x")) {
                  setConnectedWalletUI(accs[0], w.name);
                }
              });
            }
            if (statusUp) statusUp.textContent = "Wallet connected! Click Switch Account if you want a different MetaMask account.";
          } catch (err: unknown) {
            if (statusUp) statusUp.textContent = String(err instanceof Error ? err.message : err);
          }
        })();
      });
      walletListEl.appendChild(btn);
    });
  };
  renderWallets(initEip6963Discovery(renderWallets));

  if (formUp) {
    formUp.addEventListener("submit", (ev) => {
      ev.preventDefault();
      if (!validatePasswords()) {
        if (statusUp) statusUp.textContent = "Passwords must be >= 8 characters and match.";
        return;
      }
      const email = (document.getElementById("ob-email-signup") as HTMLInputElement | null)?.value ?? "";
      const password = pwInput?.value ?? "";
      void (async () => {
        try {
          if (statusUp) statusUp.textContent = "1/3 Creating Supabase account...";
          const res = await registerWithEmail(email, password);
          if (res.needsConfirmation || !res.session) {
            if (statusUp) statusUp.textContent = "Account created! Confirm your email, then Sign In.";
            setMode("signin");
            return;
          }
          const token = res.session.access_token;
          if (selectedWallet && connectedAddress) {
            if (statusUp) statusUp.textContent = "2/3 Requesting ownership nonce...";
            const nRes = await fetch(`/api/v1/meridix/wallet/nonce?address=${encodeURIComponent(connectedAddress)}`, {
              headers: { Authorization: `Bearer ${token}` },
            });
            if (nRes.ok) {
              const nd = (await nRes.json()) as { nonce_id: string; nonce_message: string };
              if (statusUp) statusUp.textContent = "3/3 Sign ownership proof (zero gas) in your wallet...";
              const sig = await signOwnershipNonce(selectedWallet.provider, connectedAddress, nd.nonce_message);
              await fetch("/api/v1/meridix/wallet/connect", {
                method: "POST",
                headers: { "Content-Type": "application/json", Authorization: `Bearer ${token}` },
                body: JSON.stringify({
                  user_main_address: connectedAddress,
                  network: "HYPERLIQUID_TESTNET",
                  nonce_id: nd.nonce_id,
                  nonce_message: nd.nonce_message,
                  signature: sig,
                }),
              });
            }
          }
          window.location.href = nextRoute;
        } catch (err: unknown) {
          if (statusUp) statusUp.textContent = String(err instanceof Error ? err.message : err);
        }
      })();
    });
  }

  if (formIn) {
    formIn.addEventListener("submit", (ev) => {
      ev.preventDefault();
      const email = (document.getElementById("ob-email-signin") as HTMLInputElement | null)?.value ?? "";
      const password = (document.getElementById("ob-password-signin") as HTMLInputElement | null)?.value ?? "";
      void (async () => {
        try {
          if (statusIn) statusIn.textContent = "Signing in...";
          await loginWithEmail(email, password);
          window.location.href = nextRoute;
        } catch (err: unknown) {
          if (statusIn) statusIn.textContent = String(err instanceof Error ? err.message : err);
        }
      })();
    });
  }

  if (googleBtn) {
    googleBtn.addEventListener("click", () => {
      void loginWithGoogle().catch((err: unknown) => {
        if (statusIn) statusIn.textContent = String(err instanceof Error ? err.message : err);
      });
    });
  }
})();
