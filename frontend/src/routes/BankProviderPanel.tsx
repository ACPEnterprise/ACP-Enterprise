import { useEffect, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { useHasPermission } from "../auth";
import { bindBankProviderAccounts, completeBankRecovery, createBankLinkToken, createBankRecoveryLinkToken, exchangeBankPublicToken, getBankProviderConnections, getBankProviderCoverage, revokeBankProviderConnection, synchronizeBankProvider } from "../api/banking";
import type { BankSummary, ProviderConnection } from "../types/banking";
import { Alert, Badge, Button, Card, CardContent, CardDescription, CardHeader, CardTitle, Select, Spinner } from "../ui";

type PlaidHandler = { open: () => void; exit: (options?: { force?: boolean }) => void; destroy: () => void };
type PlaidFactory = { create: (options: { token: string; receivedRedirectUri?: string; onSuccess: (publicToken: string) => void; onExit: (error: { error_message?: string } | null) => void }) => PlaidHandler };
declare global { interface Window { Plaid?: PlaidFactory } }

const LINK_TOKEN_KEY = "twelvehats.plaid.link_token";
const RECOVERY_CONNECTION_KEY = "twelvehats.plaid.recovery_connection";

async function loadPlaid(): Promise<PlaidFactory> {
  if (window.Plaid) return window.Plaid;
  await new Promise<void>((resolve, reject) => {
    const existing = document.querySelector<HTMLScriptElement>('script[data-twelvehats-plaid="true"]');
    if (existing) { existing.addEventListener("load", () => resolve(), { once: true }); existing.addEventListener("error", () => reject(new Error("plaid_script_failed")), { once: true }); return; }
    const script = document.createElement("script");
    script.src = "https://cdn.plaid.com/link/v2/stable/link-initialize.js";
    script.async = true;
    script.dataset.twelvehatsPlaid = "true";
    script.onload = () => resolve();
    script.onerror = () => reject(new Error("plaid_script_failed"));
    document.head.appendChild(script);
  });
  if (!window.Plaid) throw new Error("plaid_unavailable");
  return window.Plaid;
}

export function BankProviderPanel({ accounts }: { accounts: BankSummary[] }) {
  const canAdmin = useHasPermission("COMPANY_ACCOUNTING_BANK_PROVIDER_ADMIN");
  const canSync = useHasPermission("COMPANY_ACCOUNTING_BANK_PROVIDER_SYNC");
  const client = useQueryClient();
  const oauthResume = new URLSearchParams(window.location.search).get("plaid_oauth") === "resume";
  const resumeToken = oauthResume ? sessionStorage.getItem(LINK_TOKEN_KEY) : null;
  const resumeRecoveryId = oauthResume ? sessionStorage.getItem(RECOVERY_CONNECTION_KEY) : null;
  const [notice, setNotice] = useState(oauthResume && !resumeToken ? "The Chase OAuth session expired. Start a new secure connection." : "");
  const [bindings, setBindings] = useState<Record<string, string>>({});
  const connections = useQuery({ queryKey: ["banking", "provider-connections"], queryFn: getBankProviderConnections, enabled: canAdmin });
  const coverage = useQuery({ queryKey: ["banking", "provider-coverage", connections.data?.map((row) => row.id)], queryFn: async () => Object.fromEntries(await Promise.all((connections.data ?? []).filter((row) => row.state === "active").map(async (row) => [row.id, await getBankProviderCoverage(row.id)] as const))), enabled: canAdmin && Boolean(connections.data?.some((row) => row.state === "active")) });

  const refresh = async () => { await Promise.all([client.invalidateQueries({ queryKey: ["banking", "provider-connections"] }), client.invalidateQueries({ queryKey: ["banking"] })]); };
  const exchange = useMutation({ mutationFn: exchangeBankPublicToken, onSuccess: async () => { sessionStorage.removeItem(LINK_TOKEN_KEY); setNotice("Chase authorization completed. Map both accounts before synchronization."); await refresh(); }, onError: () => setNotice("The Chase authorization could not be completed. No bank token was saved.") });

  const openLink = async (token: string, receivedRedirectUri?: string, onComplete?: () => void) => {
    setNotice("");
    sessionStorage.setItem(LINK_TOKEN_KEY, token);
    try {
      const plaid = await loadPlaid();
      const handler = plaid.create({ token, receivedRedirectUri, onSuccess: (publicToken) => { handler.destroy(); if (onComplete) onComplete(); else exchange.mutate(publicToken); }, onExit: (error) => { handler.destroy(); if (error) setNotice(error.error_message || "Chase authorization exited before completion."); } });
      handler.open();
    } catch { setNotice("Secure Chase Link could not be loaded. Check the browser content-security configuration."); }
  };
  const connect = useMutation({ mutationFn: createBankLinkToken, onSuccess: ({ link_token }) => { sessionStorage.removeItem(RECOVERY_CONNECTION_KEY); void openLink(link_token); }, onError: () => setNotice("A secure Chase authorization session could not be created.") });
  const bind = useMutation({ mutationFn: ({ connection, values }: { connection: ProviderConnection; values: Record<string, string> }) => bindBankProviderAccounts(connection.id, connection.selected_accounts.map((account) => ({ provider_account_id: account.provider_account_id, bank_account_id: values[account.provider_account_id] }))), onSuccess: async () => { setNotice("Both Chase accounts are mapped and ready for read-only synchronization."); await refresh(); }, onError: () => setNotice("Both provider accounts must map to two distinct canonical checking accounts.") });
  const sync = useMutation({ mutationFn: synchronizeBankProvider, onSuccess: async (result) => { setNotice(`Synchronization completed: ${result.added_or_updated} changed transactions and ${result.balance_count} balances.`); await refresh(); }, onError: () => setNotice("Synchronization did not complete. The prior cursor and evidence remain intact.") });
  const finishRecovery = useMutation({ mutationFn: completeBankRecovery, onSuccess: async () => { sessionStorage.removeItem(LINK_TOKEN_KEY); sessionStorage.removeItem(RECOVERY_CONNECTION_KEY); setNotice("The Chase connection was repaired and is ready to synchronize."); await refresh(); }, onError: () => setNotice("Chase did not confirm that the connection was repaired.") });
  const recover = useMutation({ mutationFn: ({ id }: { id: string }) => createBankRecoveryLinkToken(id), onSuccess: ({ link_token }, { id }) => { sessionStorage.setItem(RECOVERY_CONNECTION_KEY, id); void openLink(link_token, undefined, () => finishRecovery.mutate(id)); }, onError: () => setNotice("A recovery session could not be created.") });
  const revoke = useMutation({ mutationFn: revokeBankProviderConnection, onSuccess: async () => { setNotice("The provider Item was revoked. Preserved transaction evidence remains read-only."); await refresh(); }, onError: () => setNotice("Revocation could not be confirmed by the provider.") });
  useEffect(() => {
    if (!canAdmin || !oauthResume || !resumeToken) return;
    const task = window.setTimeout(() => void openLink(resumeToken, window.location.href, resumeRecoveryId ? () => finishRecovery.mutate(resumeRecoveryId) : undefined), 0);
    return () => window.clearTimeout(task);
    // Plaid redirect resumes exactly once per mounted callback route.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [canAdmin, oauthResume, resumeRecoveryId, resumeToken]);

  if (!canAdmin) return null;
  return <Card><CardHeader><CardTitle>Chase read-only connections</CardTitle><CardDescription>Connect exactly two All County checking accounts. TwelveHats cannot initiate transfers, withdrawals, payments, or external postings.</CardDescription></CardHeader><CardContent className="space-y-4">
    <Button loading={connect.isPending || exchange.isPending} onClick={() => connect.mutate()}>Connect two Chase checking accounts</Button>
    {notice && <Alert variant={notice.includes("could not") || notice.includes("expired") ? "danger" : "success"}>{notice}</Alert>}
    {connections.isLoading && <Spinner label="Loading bank connections" />}
    {connections.data?.map((connection) => <div className="space-y-3 rounded-lg border border-stroke p-4" key={connection.id}>
      <div className="flex flex-wrap items-center justify-between gap-2"><strong>{connection.institution_name}</strong><Badge variant={connection.state === "active" ? "success" : connection.state === "login_required" ? "warning" : "neutral"}>{connection.state.replaceAll("_", " ")}</Badge></div>
      <p className="text-sm text-content-muted">Last synchronized: {connection.last_sync_at ? new Date(connection.last_sync_at).toLocaleString() : "Never"}{connection.last_error_code ? ` · ${connection.last_error_code}` : ""}</p>
      {coverage.data?.[connection.id]?.map((row) => <p className="text-sm" key={row.provider_account_id}>····{connection.selected_accounts.find((account) => account.provider_account_id === row.provider_account_id)?.mask}: provider evidence {row.provider_start ?? "unavailable"} through {row.provider_end ?? "unavailable"} · {row.state.replaceAll("_", " ")}{row.gap_start ? ` · supplement ${row.gap_start} through ${row.gap_end}` : ""}</p>)}
      {connection.state === "pending_account_binding" && <div className="space-y-3">{connection.selected_accounts.map((providerAccount) => <label className="block text-sm font-semibold" key={providerAccount.provider_account_id}>{providerAccount.name} ····{providerAccount.mask}<Select className="mt-1" aria-label={`Map ${providerAccount.name} ${providerAccount.mask}`} value={bindings[providerAccount.provider_account_id] ?? ""} onChange={(event) => setBindings((current) => ({ ...current, [providerAccount.provider_account_id]: event.target.value }))}><option value="">Select canonical checking account</option>{accounts.filter((row) => row.account.account_type === "checking").map((row) => <option key={row.account.id} value={row.account.id}>{row.account.account_name} ····{row.account.masked_identity}</option>)}</Select></label>)}<Button disabled={connection.selected_accounts.some((row) => !bindings[row.provider_account_id]) || new Set(connection.selected_accounts.map((row) => bindings[row.provider_account_id])).size !== 2} loading={bind.isPending} onClick={() => bind.mutate({ connection, values: bindings })}>Confirm both account mappings</Button></div>}
      <div className="flex flex-wrap gap-2">{connection.state === "active" && <Button disabled={!canSync} loading={sync.isPending} onClick={() => sync.mutate(connection.id)}>Synchronize now</Button>}{connection.state === "login_required" && <Button loading={recover.isPending || finishRecovery.isPending} onClick={() => recover.mutate({ id: connection.id })}>Repair Chase connection</Button>}{connection.state !== "revoked" && <Button variant="secondary" loading={revoke.isPending} onClick={() => { if (window.confirm("Revoke this read-only Chase connection? Imported evidence will be preserved.")) revoke.mutate(connection.id); }}>Revoke connection</Button>}</div>
    </div>)}
  </CardContent></Card>;
}
