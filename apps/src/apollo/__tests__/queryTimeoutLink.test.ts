import { ApolloLink, Observable, execute, gql } from '@apollo/client';
import { CallerAbortError, QueryTimeoutError, createQueryTimeoutLink } from '../queryTimeoutLink';

const QUERY = gql`query Slow { ping }`;
const MUTATION = gql`mutation Pay { pay }`;

const hangingLink = (seen: { signal?: AbortSignal }) =>
  new ApolloLink((operation) => {
    seen.signal = operation.getContext().fetchOptions?.signal;
    return new Observable(() => {});
  });

describe('queryTimeoutLink', () => {
  beforeEach(() => jest.useFakeTimers());
  afterEach(() => jest.useRealTimers());

  it('fails a hung query and aborts its fetch', () => {
    const seen: { signal?: AbortSignal } = {};
    const error = jest.fn();
    execute(createQueryTimeoutLink(1000).concat(hangingLink(seen)), { query: QUERY }).subscribe({ error });
    jest.advanceTimersByTime(999);
    expect(error).not.toHaveBeenCalled();
    jest.advanceTimersByTime(1);
    expect(error.mock.calls[0][0]).toBeInstanceOf(QueryTimeoutError);
    expect(seen.signal?.aborted).toBe(true);
  });

  it('a query can ask for a longer limit (a large file export)', () => {
    const seen: { signal?: AbortSignal } = {};
    const error = jest.fn();
    execute(createQueryTimeoutLink(1000).concat(hangingLink(seen)),
      { query: QUERY, context: { queryTimeoutMs: 5000 } }).subscribe({ error });
    jest.advanceTimersByTime(4999);
    expect(error).not.toHaveBeenCalled();
    jest.advanceTimersByTime(1);
    expect(error.mock.calls[0][0]).toBeInstanceOf(QueryTimeoutError);
  });

  it.each([0, -5, '90000', null, Infinity, NaN, 2 ** 31])('a bad queryTimeoutMs (%p) keeps the default limit', (bad) => {
    const seen: { signal?: AbortSignal } = {};
    const error = jest.fn();
    execute(createQueryTimeoutLink(1000).concat(hangingLink(seen)),
      { query: QUERY, context: { queryTimeoutMs: bad } }).subscribe({ error });
    jest.advanceTimersByTime(999);
    expect(error).not.toHaveBeenCalled();
    jest.advanceTimersByTime(1);
    expect(error.mock.calls[0][0]).toBeInstanceOf(QueryTimeoutError);
  });

  it("a caller's own signal cancels the fetch without the links below hearing an error", () => {
    const seen: { signal?: AbortSignal } = {};
    const caller = new AbortController();
    const belowError = jest.fn();
    const below = new ApolloLink((operation) => {
      seen.signal = operation.getContext().fetchOptions?.signal;
      // Like fetch: an aborted request errors (here at once, so a link below would log it).
      return new Observable((o) => { seen.signal?.addEventListener('abort', () => { belowError(); o.error(new Error('AbortError')); }); });
    });
    const error = jest.fn();
    execute(createQueryTimeoutLink(1000).concat(below),
      { query: QUERY, context: { fetchOptions: { signal: caller.signal } } }).subscribe({ error });
    expect(seen.signal).not.toBe(caller.signal);
    caller.abort();
    expect(seen.signal?.aborted).toBe(true);
    expect(error.mock.calls[0][0]).toBeInstanceOf(CallerAbortError);
    // Unsubscribed first: the abort's error went nowhere below (no error link log).
    expect(belowError).toHaveBeenCalledTimes(1); // the fetch did fail…
    expect(error).toHaveBeenCalledTimes(1); // …but only the CallerAbortError came up
    jest.advanceTimersByTime(2000);
    expect(error).toHaveBeenCalledTimes(1);
  });

  it("the caller's abort listener is removed once the query ends, and a late abort does nothing", async () => {
    const caller = new AbortController();
    const add = jest.spyOn(caller.signal, 'addEventListener');
    const remove = jest.spyOn(caller.signal, 'removeEventListener');
    const answer = new ApolloLink(() => new Observable((o) => { o.next({ data: { ping: 'pong' } }); o.complete(); }));
    const error = jest.fn();
    execute(createQueryTimeoutLink(1000).concat(answer),
      { query: QUERY, context: { fetchOptions: { signal: caller.signal } } }).subscribe({ error, next: jest.fn() });
    expect(add).toHaveBeenCalledWith('abort', expect.any(Function));
    jest.advanceTimersByTime(0);
    for (let i = 0; i < 5; i += 1) await Promise.resolve();
    expect(remove).toHaveBeenCalledWith('abort', add.mock.calls[0][1]);
    caller.abort();
    expect(error).not.toHaveBeenCalled();
  });

  it('a caller abort after the timeout already fired is no second error', () => {
    const seen: { signal?: AbortSignal } = {};
    const caller = new AbortController();
    const error = jest.fn();
    execute(createQueryTimeoutLink(1000).concat(hangingLink(seen)),
      { query: QUERY, context: { fetchOptions: { signal: caller.signal } } }).subscribe({ error });
    const remove = jest.spyOn(caller.signal, 'removeEventListener');
    jest.advanceTimersByTime(1000);
    expect(error.mock.calls[0][0]).toBeInstanceOf(QueryTimeoutError);
    expect(remove).toHaveBeenCalledWith('abort', expect.any(Function));
    caller.abort();
    expect(error).toHaveBeenCalledTimes(1);
  });

  it('a link between it and the fetch (the error link) never hears a cancelled fetch fail', () => {
    const caller = new AbortController();
    const middleError = jest.fn();
    const middle = new ApolloLink((operation, forward) => new Observable((o) => {
      const sub = forward(operation).subscribe({
        next: (v) => o.next(v), error: (e) => { middleError(e); o.error(e); }, complete: () => o.complete(),
      });
      return () => sub.unsubscribe();
    }));
    const fetchLike = new ApolloLink((operation) => new Observable((o) => {
      operation.getContext().fetchOptions?.signal?.addEventListener('abort', () => o.error(new Error('AbortError')));
    }));
    const error = jest.fn();
    execute(createQueryTimeoutLink(1000).concat(middle).concat(fetchLike),
      { query: QUERY, context: { fetchOptions: { signal: caller.signal } } }).subscribe({ error });
    caller.abort();
    expect(middleError).not.toHaveBeenCalled();
    expect(error.mock.calls[0][0]).toBeInstanceOf(CallerAbortError);
  });

  it('an already-cancelled query never reaches the links below', async () => {
    const seen: { signal?: AbortSignal } = {};
    const caller = new AbortController();
    caller.abort();
    const error = jest.fn();
    execute(createQueryTimeoutLink(1000).concat(hangingLink(seen)),
      { query: QUERY, context: { fetchOptions: { signal: caller.signal } } }).subscribe({ error });
    // The error is delivered a tick after subscribing.
    jest.advanceTimersByTime(0);
    for (let i = 0; i < 5; i += 1) await Promise.resolve();
    expect(seen.signal).toBeUndefined();
    expect(error.mock.calls[0][0]).toBeInstanceOf(CallerAbortError);
  });

  it('never times out a mutation', () => {
    const seen: { signal?: AbortSignal } = {};
    const error = jest.fn();
    execute(createQueryTimeoutLink(1000).concat(hangingLink(seen)), { query: MUTATION }).subscribe({ error });
    jest.advanceTimersByTime(60_000);
    expect(error).not.toHaveBeenCalled();
    expect(seen.signal).toBeUndefined();
  });

  it('leaves an answered query alone, even one answered synchronously', async () => {
    jest.useRealTimers();
    const answer = new ApolloLink(() => new Observable((o) => {
      o.next({ data: { ping: 'pong' } });
      o.complete();
    }));
    const next = jest.fn();
    const error = jest.fn();
    execute(createQueryTimeoutLink(20).concat(answer), { query: QUERY }).subscribe({ next, error });
    await new Promise((resolve) => setTimeout(resolve, 60));
    expect(next).toHaveBeenCalledWith({ data: { ping: 'pong' } });
    expect(error).not.toHaveBeenCalled();
  });

  it('cancels the request when the screen unsubscribes first', () => {
    const seen: { signal?: AbortSignal } = {};
    const sub = execute(createQueryTimeoutLink(1000).concat(hangingLink(seen)), { query: QUERY }).subscribe({});
    sub.unsubscribe();
    expect(seen.signal?.aborted).toBe(true);
  });
});
