import { ApolloLink, Observable } from '@apollo/client';
import { getMainDefinition } from '@apollo/client/utilities';

export const QUERY_TIMEOUT_MS = 20_000;
// The longest a query may ask for (context queryTimeoutMs).
export const MAX_QUERY_TIMEOUT_MS = 600_000;

/** A query its caller cancelled (fetchOptions.signal). */
export class CallerAbortError extends Error {
  constructor(operationName: string) {
    super(`Request cancelled by its caller (${operationName || 'anonymous'})`);
    this.name = 'AbortError';
  }
}

export class QueryTimeoutError extends Error {
  constructor(operationName: string, ms: number) {
    super(`Request timed out after ${ms / 1000}s (${operationName || 'anonymous'})`);
    this.name = 'QueryTimeoutError';
  }
}

const isQuery = (operation: Parameters<ApolloLink['request']>[0]) => {
  const definition = getMainDefinition(operation.query);
  return definition.kind === 'OperationDefinition' && definition.operation === 'query';
};

/**
 * Ends a read that never answers (a hung connection, a black-holed route) as
 * an error, so screens show their retry state instead of spinning forever.
 * The fetch itself is aborted, not just abandoned.
 *
 * Queries only: a mutation that times out on the phone may still complete on
 * the server, and surfacing it as a failure invites a second send or payment.
 * A query whose answer grows with the person's history (a file export) sets
 * its own limit with context `{ queryTimeoutMs }`.
 */
export const createQueryTimeoutLink = (ms: number = QUERY_TIMEOUT_MS) =>
  new ApolloLink((operation, forward) => {
    if (!isQuery(operation)) {
      return forward(operation);
    }
    return new Observable((observer) => {
      const controller = new AbortController();
      const { fetchOptions, queryTimeoutMs } = operation.getContext();
      // A caller's own signal (a download someone else took over) still cancels the fetch this link now owns.
      const callerSignal: AbortSignal | undefined = fetchOptions?.signal;
      // A finite value up to MAX_QUERY_TIMEOUT_MS (an Infinity or huge value would make setTimeout fire at once): else the default.
      const limit = typeof queryTimeoutMs === 'number' && Number.isFinite(queryTimeoutMs)
        && queryTimeoutMs > 0 && queryTimeoutMs <= MAX_QUERY_TIMEOUT_MS ? queryTimeoutMs : ms;
      operation.setContext({ fetchOptions: { ...fetchOptions, signal: controller.signal } });

      let finished = false;
      let subscription: { unsubscribe: () => void } | undefined;
      // The links below are unsubscribed before the fetch is aborted, so its AbortError never reaches the error
      // link's log: a cancelled download is no network error. Only the caller hears that it ended.
      const onCallerAbort = () => {
        if (finished) return;
        finished = true;
        clearTimeout(timer);
        subscription?.unsubscribe();
        controller.abort();
        observer.error(new CallerAbortError(operation.operationName));
      };
      // Armed before subscribing: a link below may answer synchronously.
      const timer = setTimeout(() => {
        if (finished) return;
        finished = true;
        callerSignal?.removeEventListener?.('abort', onCallerAbort);
        subscription?.unsubscribe();
        controller.abort();
        observer.error(new QueryTimeoutError(operation.operationName, limit));
      }, limit);
      if (callerSignal?.aborted) {
        onCallerAbort();
        return () => clearTimeout(timer);
      }
      callerSignal?.addEventListener?.('abort', onCallerAbort);
      // Ended either way (answer, error, timeout, cancel): the caller's signal no longer holds this query.
      function stopListening() { callerSignal?.removeEventListener?.('abort', onCallerAbort); }
      subscription = forward(operation).subscribe({
        next: (value) => observer.next(value),
        error: (error) => {
          finished = true;
          clearTimeout(timer);
          stopListening();
          observer.error(error);
        },
        complete: () => {
          finished = true;
          clearTimeout(timer);
          stopListening();
          observer.complete();
        },
      });

      return () => {
        stopListening();
        clearTimeout(timer);
        subscription?.unsubscribe();
        // Unsubscribed before an answer (screen left): cancel the request,
        // as Apollo's own controller would have.
        if (!finished) controller.abort();
      };
    });
  });
