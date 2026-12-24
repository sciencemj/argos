import { QueryClient, QueryObserver } from "@tanstack/react-query";
import { expect, test, vi } from "vitest";
import { keys } from "./api";
import { connectRealtime, handleMessage } from "./realtime";

test("a burst of object events invalidates each query once, a moment later", () => {
  vi.useFakeTimers();
  const queryClient = new QueryClient();
  const invalidate = vi.spyOn(queryClient, "invalidateQueries");
  for (const object_type of ["task", "task", "memory"])
    handleMessage(queryClient, { type: "object.updated", object_type });
  handleMessage(queryClient, { type: "agent.step", run_id: "r" });
  expect(invalidate).not.toHaveBeenCalled();
  vi.advanceTimersByTime(100);
  expect(invalidate.mock.calls.map(([filters]) => filters?.queryKey)).toEqual([
    ["tasks"],
    ["today"],
    ["review"],
    ["memories"],
    ["runs"],
    ["events-log"],
    ["command"],
  ]);
  vi.useRealTimers();
});

test("job events invalidate the job list", () => {
  const queryClient = new QueryClient();
  const invalidate = vi.spyOn(queryClient, "invalidateQueries");
  handleMessage(queryClient, { type: "job.updated" });
  expect(invalidate.mock.calls.map(([filters]) => filters?.queryKey)).toEqual([
    ["jobs"],
  ]);
  // A model download's progress also refreshes the model list in Settings.
  handleMessage(queryClient, {
    type: "job.updated",
    job: { kind: "download" },
  });
  expect(invalidate).toHaveBeenCalledWith({
    queryKey: ["knowledge", "settings"],
  });
  expect(invalidate).toHaveBeenCalledWith({ queryKey: ["mlx", "models"] });
  expect(invalidate).toHaveBeenCalledWith({ queryKey: ["voice"] });
  expect(invalidate).toHaveBeenCalledWith({ queryKey: ["mlx", "location"] });
});

test("progress of a listed job is patched in place without refetching", () => {
  const queryClient = new QueryClient();
  const running = { id: "j1", kind: "download", status: "running" as const };
  queryClient.setQueryData(["jobs"], [{ ...running, done: 1, total: 10 }]);
  const invalidate = vi.spyOn(queryClient, "invalidateQueries");
  handleMessage(queryClient, {
    type: "job.updated",
    job: { ...running, done: 5, total: 10 },
  });
  expect(invalidate).not.toHaveBeenCalled();
  expect(queryClient.getQueryData(["jobs"])).toEqual([
    { ...running, done: 5, total: 10 },
  ]);
  // Done: the lists that show the model refresh.
  handleMessage(queryClient, {
    type: "job.updated",
    job: { ...running, status: "done" },
  });
  expect(invalidate).toHaveBeenCalledWith({ queryKey: ["mlx", "models"] });
  // So do the composer's model picker (each connection's models) and the bots.
  expect(invalidate).toHaveBeenCalledWith({ queryKey: ["providers"] });
  expect(invalidate).toHaveBeenCalledWith({ queryKey: ["bots"] });
});

test("the first connection cancels in-flight loads, then refetches", async () => {
  const sockets: { onopen?: () => void; close: () => void }[] = [];
  vi.stubGlobal(
    "WebSocket",
    class {
      onopen?: () => void;
      constructor() {
        sockets.push(this);
      }
      close() {}
    },
  );
  const queryClient = new QueryClient();
  const invalidate = vi.spyOn(queryClient, "invalidateQueries");
  const cancel = vi.spyOn(queryClient, "cancelQueries");
  const refetch = vi.spyOn(queryClient, "refetchQueries");
  const stop = connectRealtime(queryClient);
  sockets[0]?.onopen?.();
  expect(invalidate).toHaveBeenCalledWith({ refetchType: "none" });
  expect(cancel).toHaveBeenCalled();
  await vi.waitFor(() =>
    expect(refetch).toHaveBeenCalledWith({ type: "active" }),
  );
  expect(cancel.mock.invocationCallOrder[0]).toBeLessThan(
    refetch.mock.invocationCallOrder[0] ?? 0,
  );
  stop();
  vi.unstubAllGlobals();
});

test("an initial load in flight when the socket opens is cancelled and loaded again", async () => {
  const sockets: { onopen?: () => void }[] = [];
  vi.stubGlobal(
    "WebSocket",
    class {
      onopen?: () => void;
      constructor() {
        sockets.push(this);
      }
      close() {}
    },
  );
  const queryClient = new QueryClient();
  let calls = 0;
  const answers: ((value: string) => void)[] = [];
  const observer = new QueryObserver(queryClient, {
    queryKey: ["spaces"],
    queryFn: ({ signal }) =>
      new Promise<string>((resolve, reject) => {
        calls += 1;
        answers.push(resolve);
        signal.addEventListener("abort", () => reject(new Error("aborted")));
      }),
  });
  const unsubscribe = observer.subscribe(() => {});
  expect(calls).toBe(1); // the pre-socket load, still pending
  const stop = connectRealtime(queryClient);
  sockets[0]?.onopen?.();
  await vi.waitFor(() => expect(calls).toBe(2));
  answers[0]?.("stale");
  answers[1]?.("fresh");
  await vi.waitFor(() =>
    expect(queryClient.getQueryData(["spaces"])).toBe("fresh"),
  );
  unsubscribe();
  stop();
  vi.unstubAllGlobals();
});

test("a changed connection refreshes the bots, whose thinking menu follows its model", () => {
  vi.useFakeTimers();
  const queryClient = new QueryClient();
  const invalidate = vi.spyOn(queryClient, "invalidateQueries");
  handleMessage(queryClient, {
    type: "object.updated",
    object_type: "model_provider",
  });
  vi.advanceTimersByTime(100);
  expect(invalidate).toHaveBeenCalledWith({ queryKey: keys.bots });
  vi.useRealTimers();
});
