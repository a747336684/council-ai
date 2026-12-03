/** Map api_model ids to Local Edition Spec §3 display names.
 *
 * Source of truth for UI labels (精简版 §3 角色表):
 * Gemini 3.5 Flash / GPT-5.4 / Kimi K2.6 / Opus 4.8 / GPT-5.6 Sol /
 * Sonnet 5 / GPT-5.5 / GPT-5.2 / Sonnet 4.6 / Opus 4.6 / Gemini 3.1 Pro /
 * GLM 5.2 / DeepSeek V4 Pro / Grok 4.3 / SpaceXAI 4.5 / Kimi K2.7 Code /
 * Grok Build 0.1 / Opus 4.7
 *
 * api_model stays the probe id for selection; only the display string changes.
 */

const DISPLAY_NAMES: Record<string, string> = {
  "gemini-3.5-flash": "Gemini 3.5 Flash",
  "gpt-5.4": "GPT-5.4",
  "kimi-k2.6": "Kimi K2.6",
  "opus-4.8": "Opus 4.8",
  "gpt-5.6-sol": "GPT-5.6 Sol",
  "sonnet-5": "Sonnet 5",
  "gpt-5.5": "GPT-5.5",
  "gpt-5.2": "GPT-5.2",
  "sonnet-4.6": "Sonnet 4.6",
  "opus-4.6": "Opus 4.6",
  "gemini-3.1-pro": "Gemini 3.1 Pro",
  "glm-5.2": "GLM 5.2",
  "deepseek-v4-pro": "DeepSeek V4 Pro",
  "grok-4.3": "Grok 4.3",
  "spacexai-4.5": "SpaceXAI 4.5",
  "kimi-k2.7-code": "Kimi K2.7 Code",
  "grok-build-0.1": "Grok Build 0.1",
  "opus-4.7": "Opus 4.7",
};

/** Always prefer Spec §3 display style for known models.
 *
 * Registry display_name is only used when the model is NOT in the Spec table
 * (off-whitelist / unknown probe ids). This guarantees every UI surface shows
 * document-style names like "GPT-5.6 Sol" instead of raw ids like "gpt-5.6-sol".
 */
export function formatModelName(
  apiModel: string | null | undefined,
  registryDisplayName?: string | null,
): string {
  if (!apiModel) return "";
  const fromSpec = DISPLAY_NAMES[apiModel];
  if (fromSpec) return fromSpec;
  // Also accept a registry value that is already a Spec-style label.
  if (registryDisplayName && registryDisplayName.trim()) {
    const trimmed = registryDisplayName.trim();
    // If registry still stores the raw id, keep showing the id rather than
    // inventing a name; otherwise trust the registry label.
    if (trimmed !== apiModel) return trimmed;
  }
  return apiModel;
}
