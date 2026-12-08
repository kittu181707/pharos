const PREFIX = "pharos-case-sample:";

export function rememberCaseSample(getStorage: () => Storage, caseId: string, sampleId: string | null) {
  if (sampleId === null) return;
  try {
    getStorage().setItem(PREFIX + caseId, sampleId);
  } catch {
    // Browsers that deny local storage can still open and revise an active sample.
  }
}

export function savedCaseSample(getStorage: () => Storage, caseId: string, samples: readonly { id: string }[]): string | null {
  try {
    const id = getStorage().getItem(PREFIX + caseId);
    return samples.some(sample => sample.id === id) ? id : null;
  } catch {
    return null;
  }
}
