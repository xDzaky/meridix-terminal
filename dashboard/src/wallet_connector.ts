/**
 * MERIDIX Multi-Wallet Discovery (EIP-6963) & Hyperliquid EIP-712 Signing Engine.
 * Supports MetaMask, Rabby, Phantom (EVM), Coinbase Wallet, OKX, Trust & Brave Wallet.
 */

export interface Eip1193Provider {
  request(args: { method: string; params?: unknown[] }): Promise<unknown>;
  on?: (event: string, listener: (...args: unknown[]) => void) => void;
}

export interface DiscoveredWallet {
  id: string;
  name: string;
  icon: string;
  rdns: string;
  provider: Eip1193Provider;
}

export interface SplitSignature {
  r: string;
  s: string;
  v: number;
}

const _discoveredWallets = new Map<string, DiscoveredWallet>();
const _discoveryListeners: Array<(wallets: DiscoveredWallet[]) => void> = [];
let _discoveryInitialized = false;

export function initEip6963Discovery(onUpdate?: (wallets: DiscoveredWallet[]) => void): DiscoveredWallet[] {
  if (onUpdate && !_discoveryListeners.includes(onUpdate)) {
    _discoveryListeners.push(onUpdate);
  }
  if (!_discoveryInitialized && typeof window !== "undefined") {
    _discoveryInitialized = true;
    window.addEventListener("eip6963:announceProvider", (ev: Event) => {
      const detail = (ev as CustomEvent<{
        info?: { uuid?: string; name?: string; icon?: string; rdns?: string };
        provider?: Eip1193Provider;
      }>).detail;
      if (!detail?.provider || !detail.info?.name) return;
      const key = detail.info.rdns || detail.info.uuid || detail.info.name;
      _discoveredWallets.set(key, {
        id: key,
        name: detail.info.name,
        icon: detail.info.icon || "",
        rdns: detail.info.rdns || "",
        provider: detail.provider,
      });
      const list = getDiscoveredWallets();
      for (const cb of _discoveryListeners) {
        cb(list);
      }
    });
    window.dispatchEvent(new Event("eip6963:requestProvider"));
  } else if (typeof window !== "undefined") {
    window.dispatchEvent(new Event("eip6963:requestProvider"));
  }
  // Fallback to injected window.ethereum if no EIP-6963 providers announced yet
  const win = window as unknown as { ethereum?: Eip1193Provider & { isMetaMask?: boolean; isRabby?: boolean; isPhantom?: boolean; isCoinbaseWallet?: boolean } };
  if (_discoveredWallets.size === 0 && win.ethereum) {
    const fallbackName = win.ethereum.isRabby
      ? "Rabby Wallet"
      : win.ethereum.isPhantom
        ? "Phantom (EVM)"
        : win.ethereum.isCoinbaseWallet
          ? "Coinbase Wallet"
          : win.ethereum.isMetaMask
            ? "MetaMask"
            : "Browser EVM Wallet";
    _discoveredWallets.set("window.ethereum", {
      id: "window.ethereum",
      name: fallbackName,
      icon: "",
      rdns: "injected.ethereum",
      provider: win.ethereum,
    });
  }
  return getDiscoveredWallets();
}

export function getDiscoveredWallets(): DiscoveredWallet[] {
  return Array.from(_discoveredWallets.values());
}

export function splitEip712Signature(sigHex: string): SplitSignature {
  const clean = sigHex.startsWith("0x") ? sigHex.slice(2) : sigHex;
  if (clean.length < 130) {
    throw new Error("Invalid EIP-712 signature length.");
  }
  const r = "0x" + clean.slice(0, 64);
  const s = "0x" + clean.slice(64, 128);
  let v = parseInt(clean.slice(128, 130), 16);
  if (v < 27) v += 27;
  return { r, s, v };
}

export async function ensureWalletChain(provider: Eip1193Provider, signatureChainIdHex: string): Promise<void> {
  const currentChain = String(await provider.request({ method: "eth_chainId" })).toLowerCase();
  if (currentChain === signatureChainIdHex.toLowerCase()) return;
  try {
    await provider.request({
      method: "wallet_switchEthereumChain",
      params: [{ chainId: signatureChainIdHex }],
    });
  } catch (err: unknown) {
    const code = (err as { code?: number })?.code;
    if (code === 4902) {
      const isMainnet = signatureChainIdHex.toLowerCase() === "0xa4b1";
      await provider.request({
        method: "wallet_addEthereumChain",
        params: [
          isMainnet
            ? {
                chainId: "0xa4b1",
                chainName: "Arbitrum One",
                nativeCurrency: { name: "Ether", symbol: "ETH", decimals: 18 },
                rpcUrls: ["https://arb1.arbitrum.io/rpc"],
                blockExplorerUrls: ["https://arbiscan.io"],
              }
            : {
                chainId: "0x66eee",
                chainName: "Arbitrum Sepolia",
                nativeCurrency: { name: "Ether", symbol: "ETH", decimals: 18 },
                rpcUrls: ["https://sepolia-rollup.arbitrum.io/rpc"],
                blockExplorerUrls: ["https://sepolia.arbiscan.io"],
              },
        ],
      });
    } else {
      throw err;
    }
  }
}

export async function requestWalletAccount(provider: Eip1193Provider, forceAccountPicker = false): Promise<string> {
  if (forceAccountPicker) {
    try {
      await provider.request({
        method: "wallet_requestPermissions",
        params: [{ eth_accounts: {} }],
      });
    } catch {
      // Fall back to eth_requestAccounts if wallet doesn't support wallet_requestPermissions
    }
  }
  const accounts = (await provider.request({ method: "eth_requestAccounts" })) as string[];
  if (!Array.isArray(accounts) || !accounts[0] || !accounts[0].startsWith("0x")) {
    throw new Error("No EVM (0x...) account selected. Phantom users: switch to Ethereum address.");
  }
  return accounts[0];
}

export async function signOwnershipNonce(
  provider: Eip1193Provider,
  userAddress: string,
  nonceMessage: string
): Promise<string> {
  const sig = await provider.request({
    method: "personal_sign",
    params: [nonceMessage, userAddress],
  });
  return String(sig);
}

export async function signHyperliquidApproveAgent(params: {
  provider: Eip1193Provider;
  userAddress: string;
  agentAddress: string;
  hyperliquidChain: "Mainnet" | "Testnet";
  chainId: number;
  signatureChainIdHex: string;
  agentName?: string;
}): Promise<{ action: Record<string, unknown>; nonce: number; signature: SplitSignature }> {
  await ensureWalletChain(params.provider, params.signatureChainIdHex);
  const nonce = Date.now();
  const agentName = params.agentName || "MeridixBot";
  const typedData = {
    domain: {
      name: "HyperliquidSignTransaction",
      version: "1",
      chainId: params.chainId,
      verifyingContract: "0x0000000000000000000000000000000000000000",
    },
    types: {
      EIP712Domain: [
        { name: "name", type: "string" },
        { name: "version", type: "string" },
        { name: "chainId", type: "uint256" },
        { name: "verifyingContract", type: "address" },
      ],
      "HyperliquidTransaction:ApproveAgent": [
        { name: "hyperliquidChain", type: "string" },
        { name: "agentAddress", type: "address" },
        { name: "agentName", type: "string" },
        { name: "nonce", type: "uint64" },
      ],
    },
    primaryType: "HyperliquidTransaction:ApproveAgent",
    message: {
      hyperliquidChain: params.hyperliquidChain,
      agentAddress: params.agentAddress,
      agentName,
      nonce,
    },
  };
  const sigHex = String(
    await params.provider.request({
      method: "eth_signTypedData_v4",
      params: [params.userAddress, JSON.stringify(typedData)],
    })
  );
  return {
    action: {
      type: "approveAgent",
      hyperliquidChain: params.hyperliquidChain,
      signatureChainId: params.signatureChainIdHex,
      agentAddress: params.agentAddress,
      agentName,
      nonce,
    },
    nonce,
    signature: splitEip712Signature(sigHex),
  };
}

export async function signHyperliquidApproveBuilderFee(params: {
  provider: Eip1193Provider;
  userAddress: string;
  builderWallet: string;
  maxFeeRate: string;
  hyperliquidChain: "Mainnet" | "Testnet";
  chainId: number;
  signatureChainIdHex: string;
}): Promise<{ action: Record<string, unknown>; nonce: number; signature: SplitSignature }> {
  await ensureWalletChain(params.provider, params.signatureChainIdHex);
  const nonce = Date.now();
  const typedData = {
    domain: {
      name: "HyperliquidSignTransaction",
      version: "1",
      chainId: params.chainId,
      verifyingContract: "0x0000000000000000000000000000000000000000",
    },
    types: {
      EIP712Domain: [
        { name: "name", type: "string" },
        { name: "version", type: "string" },
        { name: "chainId", type: "uint256" },
        { name: "verifyingContract", type: "address" },
      ],
      "HyperliquidTransaction:ApproveBuilderFee": [
        { name: "hyperliquidChain", type: "string" },
        { name: "maxFeeRate", type: "string" },
        { name: "builder", type: "address" },
        { name: "nonce", type: "uint64" },
      ],
    },
    primaryType: "HyperliquidTransaction:ApproveBuilderFee",
    message: {
      hyperliquidChain: params.hyperliquidChain,
      maxFeeRate: params.maxFeeRate,
      builder: params.builderWallet,
      nonce,
    },
  };
  const sigHex = String(
    await params.provider.request({
      method: "eth_signTypedData_v4",
      params: [params.userAddress, JSON.stringify(typedData)],
    })
  );
  return {
    action: {
      type: "approveBuilderFee",
      hyperliquidChain: params.hyperliquidChain,
      signatureChainId: params.signatureChainIdHex,
      maxFeeRate: params.maxFeeRate,
      builder: params.builderWallet,
      nonce,
    },
    nonce,
    signature: splitEip712Signature(sigHex),
  };
}
