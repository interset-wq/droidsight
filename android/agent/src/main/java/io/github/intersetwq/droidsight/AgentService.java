package io.github.intersetwq.droidsight;

import android.accessibilityservice.AccessibilityService;
import android.accessibilityservice.GestureDescription;
import android.content.Context;
import android.graphics.Path;
import android.graphics.Rect;
import android.net.LocalServerSocket;
import android.net.LocalSocket;
import android.os.Build;
import android.os.Bundle;
import android.text.TextUtils;
import android.util.DisplayMetrics;
import android.view.Display;
import android.view.WindowManager;
import android.view.accessibility.AccessibilityEvent;
import android.view.accessibility.AccessibilityNodeInfo;

import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;

import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.URLDecoder;
import java.nio.charset.StandardCharsets;
import java.util.ArrayDeque;
import java.util.ArrayList;
import java.util.Iterator;
import java.util.List;

/**
 * Accessibility service exposing a tiny loopback HTTP API for droidsight.
 *
 * This keeps accessibility queries and actions fast (~10-50ms instead of
 * spawning uiautomator dump for 2 seconds), provides a buffered event stream
 * for transient toasts, and can set text on editable nodes including Unicode.
 */
public class AgentService extends AccessibilityService {
    private static final String SOCKET_NAME = "droidsight";
    private static final int MAX_EVENTS = 500;

    private static volatile boolean running = false;

    private LocalServerSocket serverSocket;
    private Thread acceptThread;
    private volatile boolean stopped = false;

    private final Object eventsLock = new Object();
    private final ArrayDeque<RecordedEvent> eventLog = new ArrayDeque<>();
    private long nextEventId = 1;
    private long lastEventId = 0;
    private volatile String lastPackage = "";
    private volatile String lastClassName = "";
    private volatile String lastClassPackage = "";
    private volatile String lastWindowText = "";

    public static boolean isRunning() {
        return running;
    }

    private static class RecordedEvent {
        final long id;
        final String type;
        final String packageName;
        final String className;
        final String text;
        final String desc;
        final long timestampMs;

        RecordedEvent(long id, String type, String packageName, String className,
                      String text, String desc, long timestampMs) {
            this.id = id;
            this.type = type;
            this.packageName = packageName;
            this.className = className;
            this.text = text;
            this.desc = desc;
            this.timestampMs = timestampMs;
        }

        JSONObject toJson() throws JSONException {
            JSONObject o = new JSONObject();
            o.put("id", id);
            o.put("type", type);
            o.put("package", packageName);
            o.put("class", className);
            o.put("text", text);
            o.put("desc", desc);
            o.put("timestamp_ms", timestampMs);
            return o;
        }
    }

    @Override
    protected void onServiceConnected() {
        super.onServiceConnected();
        running = true;
        stopped = false;
        startServer();
    }

    @Override
    public void onInterrupt() {
        // Nothing to do; service remains connected.
    }

    @Override
    public boolean onUnbind(android.content.Intent intent) {
        stopServer();
        running = false;
        return super.onUnbind(intent);
    }

    @Override
    public void onDestroy() {
        stopServer();
        running = false;
        super.onDestroy();
    }

    private synchronized void startServer() {
        if (serverSocket != null) return;
        try {
            serverSocket = new LocalServerSocket(SOCKET_NAME);
        } catch (IOException e) {
            // A stale socket from a crashed process should disappear with the
            // process; retry once in the background.
            new Thread(() -> {
                try {
                    Thread.sleep(300);
                } catch (InterruptedException ignored) {
                }
                if (!stopped) {
                    try {
                        serverSocket = new LocalServerSocket(SOCKET_NAME);
                        spawnAcceptLoop();
                    } catch (IOException ignored) {
                    }
                }
            }).start();
            return;
        }
        spawnAcceptLoop();
    }

    private void spawnAcceptLoop() {
        acceptThread = new Thread(() -> {
            while (!stopped && serverSocket != null) {
                try {
                    LocalSocket socket = serverSocket.accept();
                    new Thread(() -> handleSocket(socket)).start();
                } catch (IOException e) {
                    if (!stopped) {
                        try {
                            Thread.sleep(50);
                        } catch (InterruptedException ignored) {
                        }
                    }
                }
            }
        }, "droidsight-accept");
        acceptThread.start();
    }

    private synchronized void stopServer() {
        stopped = true;
        if (serverSocket != null) {
            try {
                serverSocket.close();
            } catch (IOException ignored) {
            }
            serverSocket = null;
        }
    }

    @Override
    public void onAccessibilityEvent(AccessibilityEvent event) {
        if (event == null) return;
        int typeInt = event.getEventType();
        String type = eventTypeName(typeInt);
        if (type == null) return;
        String packageName = safe(event.getPackageName());
        String className = safe(event.getClassName());
        String text = joinText(event.getText());
        String desc = event.getContentDescription() == null
                ? ""
                : event.getContentDescription().toString();
        if ("TYPE_WINDOW_CONTENT_CHANGED".equals(type) && text.isEmpty() && desc.isEmpty()) {
            return;
        }
        if ("TYPE_VIEW_TEXT_CHANGED".equals(type) && text.isEmpty() && desc.isEmpty()) {
            // Still useful for "field cleared" events.
            text = "";
        }
        long now = System.currentTimeMillis();
        synchronized (eventsLock) {
            long id = nextEventId++;
            lastEventId = id;
            eventLog.addLast(new RecordedEvent(id, type, packageName, className, text, desc, now));
            while (eventLog.size() > MAX_EVENTS) {
                eventLog.removeFirst();
            }
            eventsLock.notifyAll();
        }
        if ("TYPE_WINDOW_STATE_CHANGED".equals(type)) {
            if (!packageName.isEmpty()) lastPackage = packageName;
            if (!className.isEmpty()) {
                lastClassName = className;
                lastClassPackage = packageName;
            }
            if (!text.isEmpty()) lastWindowText = text;
        }
    }

    private static String eventTypeName(int type) {
        switch (type) {
            case AccessibilityEvent.TYPE_WINDOW_STATE_CHANGED:
                return "TYPE_WINDOW_STATE_CHANGED";
            case AccessibilityEvent.TYPE_NOTIFICATION_STATE_CHANGED:
                return "TYPE_NOTIFICATION_STATE_CHANGED";
            case AccessibilityEvent.TYPE_VIEW_TEXT_CHANGED:
                return "TYPE_VIEW_TEXT_CHANGED";
            case AccessibilityEvent.TYPE_WINDOW_CONTENT_CHANGED:
                return "TYPE_WINDOW_CONTENT_CHANGED";
            case AccessibilityEvent.TYPE_ANNOUNCEMENT:
                return "TYPE_ANNOUNCEMENT";
            default:
                return null;
        }
    }

    private static String joinText(List<CharSequence> parts) {
        if (parts == null || parts.isEmpty()) return "";
        return TextUtils.join(" ", parts).toString().trim();
    }

    private static String safe(CharSequence value) {
        return value == null ? "" : value.toString().trim();
    }

    private void handleSocket(LocalSocket socket) {
        try {
            socket.setSoTimeout(15000);
            InputStream in = socket.getInputStream();
            OutputStream out = socket.getOutputStream();
            String requestLine = readLine(in);
            if (requestLine == null || requestLine.isEmpty()) return;
            String[] parts = requestLine.split(" ");
            if (parts.length < 2) return;
            String method = parts[0].toUpperCase();
            String target = parts[1];
            int contentLength = 0;
            String line;
            while ((line = readLine(in)) != null && !line.isEmpty()) {
                int colon = line.indexOf(':');
                if (colon > 0) {
                    String name = line.substring(0, colon).trim().toLowerCase();
                    String value = line.substring(colon + 1).trim();
                    if ("content-length".equals(name)) {
                        try {
                            contentLength = Integer.parseInt(value);
                        } catch (NumberFormatException ignored) {
                        }
                    }
                }
            }
            byte[] bodyBytes = new byte[0];
            if (contentLength > 0) {
                bodyBytes = readExactly(in, contentLength);
            }
            String body = new String(bodyBytes, StandardCharsets.UTF_8);
            String path = target;
            String query = "";
            int q = target.indexOf('?');
            if (q >= 0) {
                path = target.substring(0, q);
                query = target.substring(q + 1);
            }
            try {
                if ("GET".equals(method) && "/health".equals(path)) {
                    JSONObject result = new JSONObject();
                    result.put("ok", true);
                    result.put("service", true);
                    result.put("version", "0.1.0");
                    AccessibilityNodeInfo root = getRootInActiveWindow();
                    String currentPackage = root != null && root.getPackageName() != null
                            ? root.getPackageName().toString()
                            : lastPackage;
                    result.put("package", currentPackage);
                    result.put("activity", currentPackage != null && currentPackage.equals(lastClassPackage)
                            ? lastClassName
                            : "");
                    writeJson(out, 200, result);
                } else if ("GET".equals(method) && "/snapshot".equals(path)) {
                    writeJson(out, 200, buildSnapshot());
                } else if ("GET".equals(method) && "/events".equals(path)) {
                    writeJson(out, 200, handleEvents(query));
                } else if ("POST".equals(method) && "/tap".equals(path)) {
                    writeJson(out, 200, handleTap(new JSONObject(body)));
                } else if ("POST".equals(method) && "/input".equals(path)) {
                    writeJson(out, 200, handleInput(new JSONObject(body)));
                } else if ("POST".equals(method) && "/swipe".equals(path)) {
                    writeJson(out, 200, handleSwipe(new JSONObject(body)));
                } else {
                    JSONObject error = new JSONObject();
                    error.put("ok", false);
                    error.put("error", "not found");
                    writeJson(out, 404, error);
                }
            } catch (Exception e) {
                try {
                    JSONObject error = new JSONObject();
                    error.put("ok", false);
                    error.put("error", e.getClass().getSimpleName() + ": " + e.getMessage());
                    writeJson(out, 200, error);
                } catch (Exception ignored) {
                }
            }
        } catch (IOException ignored) {
        } finally {
            try {
                socket.close();
            } catch (IOException ignored) {
            }
        }
    }

    private static String readLine(InputStream in) throws IOException {
        ByteArrayOutputStream buffer = new ByteArrayOutputStream();
        int previous = -1;
        while (true) {
            int b = in.read();
            if (b < 0) {
                if (buffer.size() == 0) return null;
                break;
            }
            if (b == '\n') break;
            if (previous == '\r') {
                // ignore stray CR in previous logic
            }
            if (b != '\r') buffer.write(b);
        }
        return new String(buffer.toByteArray(), StandardCharsets.UTF_8);
    }

    private static byte[] readExactly(InputStream in, int length) throws IOException {
        byte[] data = new byte[length];
        int offset = 0;
        while (offset < length) {
            int read = in.read(data, offset, length - offset);
            if (read < 0) break;
            offset += read;
        }
        if (offset == length) return data;
        byte[] trimmed = new byte[offset];
        System.arraycopy(data, 0, trimmed, 0, offset);
        return trimmed;
    }

    private static void writeJson(OutputStream out, int status, JSONObject payload) throws IOException {
        byte[] bytes = payload.toString().getBytes(StandardCharsets.UTF_8);
        String header = "HTTP/1.1 " + status + (status == 200 ? " OK" : " Error") + "\r\n"
                + "Content-Type: application/json; charset=utf-8\r\n"
                + "Content-Length: " + bytes.length + "\r\n"
                + "Connection: close\r\n\r\n";
        out.write(header.getBytes(StandardCharsets.UTF_8));
        out.write(bytes);
        out.flush();
    }

    private long cursor() {
        synchronized (eventsLock) {
            return lastEventId;
        }
    }

    private JSONObject handleEvents(String query) throws JSONException {
        String sinceValue = queryParam(query, "since");
        String waitValue = queryParam(query, "wait");
        String peekValue = queryParam(query, "peek");
        long since = 0;
        if (sinceValue != null) {
            try {
                since = Long.parseLong(sinceValue);
            } catch (NumberFormatException ignored) {
            }
        }
        long waitMs = 0;
        if (waitValue != null) {
            try {
                waitMs = Math.max(0, Math.min(15000, Long.parseLong(waitValue)));
            } catch (NumberFormatException ignored) {
            }
        }
        boolean peek = "1".equals(peekValue);
        if (!peek && waitMs > 0) {
            long deadline = System.currentTimeMillis() + waitMs;
            synchronized (eventsLock) {
                long remaining;
                while ((remaining = deadline - System.currentTimeMillis()) > 0) {
                    try {
                        eventsLock.wait(Math.min(remaining, 100));
                    } catch (InterruptedException ignored) {
                        break;
                    }
                }
            }
        }
        JSONObject result = new JSONObject();
        JSONArray events = new JSONArray();
        long cursor;
        synchronized (eventsLock) {
            cursor = lastEventId;
            for (RecordedEvent event : eventLog) {
                if (event.id > since) {
                    events.put(event.toJson());
                }
            }
        }
        result.put("ok", true);
        result.put("cursor", cursor);
        result.put("events", events);
        return result;
    }

    private static String queryParam(String query, String name) {
        if (query == null || query.isEmpty()) return null;
        for (String pair : query.split("&")) {
            int eq = pair.indexOf('=');
            if (eq < 0) continue;
            String key = pair.substring(0, eq);
            if (!name.equals(key)) continue;
            try {
                return URLDecoder.decode(pair.substring(eq + 1), "UTF-8");
            } catch (Exception ignored) {
                return pair.substring(eq + 1);
            }
        }
        return null;
    }

    private JSONObject buildSnapshot() throws JSONException {
        AccessibilityNodeInfo root = getRootInActiveWindow();
        WindowManager wm = (WindowManager) getSystemService(Context.WINDOW_SERVICE);
        DisplayMetrics dm = new DisplayMetrics();
        Display display = wm.getDefaultDisplay();
        display.getRealMetrics(dm);
        JSONArray nodes = new JSONArray();
        if (root != null) {
            traverse(root, 0, nodes, new int[]{0});
        }
        JSONObject result = new JSONObject();
        result.put("ok", true);
        String pkg = root != null && root.getPackageName() != null
                ? root.getPackageName().toString()
                : lastPackage;
        String activity = pkg != null && pkg.equals(lastClassPackage)
                ? lastClassName
                : "";
        result.put("package", pkg);
        result.put("activity", activity);
        result.put("screen_width", dm.widthPixels);
        result.put("screen_height", dm.heightPixels);
        result.put("density_dpi", dm.densityDpi);
        result.put("rotation", display.getRotation());
        result.put("event_cursor", cursor());
        result.put("nodes", nodes);
        return result;
    }

    private void traverse(AccessibilityNodeInfo node, int depth, JSONArray out, int[] counter) {
        if (node == null || counter[0] >= 900) return;
        Rect bounds = new Rect();
        node.getBoundsInScreen(bounds);
        boolean validBounds = bounds.width() > 0 && bounds.height() > 0;
        boolean visible = Build.VERSION.SDK_INT < 21 || node.isVisibleToUser();
        if (!validBounds || !visible) {
            return;
        }
        String text = safe(node.getText());
        String desc = safe(node.getContentDescription());
        String rid = safe(node.getViewIdResourceName());
        String cls = safe(node.getClassName());
        String pkg = safe(node.getPackageName());
        boolean clickable = node.isClickable();
        boolean longClickable = node.isLongClickable();
        boolean checkable = node.isCheckable();
        boolean checked = node.isChecked();
        boolean scrollable = node.isScrollable();
        String tooltip = Build.VERSION.SDK_INT >= Build.VERSION_CODES.P
                ? safe(node.getTooltipText())
                : "";
        String hint = safe(node.getHintText());
        String stateDescription = Build.VERSION.SDK_INT >= Build.VERSION_CODES.R
                ? safe(node.getStateDescription())
                : "";
        String error = safe(node.getError());
        boolean editable = node.isEditable();
        boolean focused = node.isFocused();
        boolean selected = node.isSelected();
        boolean enabled = node.isEnabled();
        boolean meaningful = !text.isEmpty() || !desc.isEmpty() || !rid.isEmpty()
                || !tooltip.isEmpty() || !hint.isEmpty() || !stateDescription.isEmpty()
                || !error.isEmpty() || clickable || longClickable || checkable
                || checked || scrollable || editable || focused || selected;
        int nextDepth = depth;
        if (meaningful) {
            try {
                JSONObject item = new JSONObject();
                item.put("source", "a11y");
                item.put("text", text);
                item.put("desc", desc);
                item.put("resource_id", rid);
                item.put("class", cls);
                item.put("package", pkg);
                item.put("tooltip", tooltip);
                item.put("hint", hint);
                item.put("state_description", stateDescription);
                item.put("error", error);
                JSONArray b = new JSONArray();
                b.put(bounds.left);
                b.put(bounds.top);
                b.put(bounds.right);
                b.put(bounds.bottom);
                item.put("bounds", b);
                item.put("center", new JSONArray().put(bounds.centerX()).put(bounds.centerY()));
                item.put("depth", depth);
                JSONArray flags = new JSONArray();
                if (clickable) flags.put("click");
                if (longClickable) flags.put("longclick");
                if (scrollable) flags.put("scroll");
                if (editable) flags.put("edit");
                if (checkable) flags.put("checkable");
                if (checked) flags.put("checked");
                if (focused) flags.put("focused");
                if (selected) flags.put("selected");
                if (!enabled) flags.put("disabled");
                item.put("flags", flags);
                item.put("enabled", enabled);
                out.put(item);
                counter[0]++;
                nextDepth = depth + 1;
            } catch (JSONException ignored) {
            }
        }
        int childCount = node.getChildCount();
        for (int i = 0; i < childCount; i++) {
            AccessibilityNodeInfo child = node.getChild(i);
            if (child != null) {
                traverse(child, nextDepth, out, counter);
            }
        }
    }

    private JSONObject handleTap(JSONObject payload) throws JSONException {
        int x = payload.optInt("x", 0);
        int y = payload.optInt("y", 0);
        boolean longPress = payload.optBoolean("long", false);
        JSONObject selector = payload.optJSONObject("selector");
        AccessibilityNodeInfo root = getRootInActiveWindow();
        AccessibilityNodeInfo target = selector == null ? null : findNode(root, selector);
        if (target != null) {
            boolean clickable = longPress ? target.isLongClickable() : target.isClickable();
            if (clickable) {
                int action = longPress
                        ? AccessibilityNodeInfo.ACTION_LONG_CLICK
                        : AccessibilityNodeInfo.ACTION_CLICK;
                if (target.performAction(action)) {
                    JSONObject result = new JSONObject();
                    result.put("ok", true);
                    result.put("method", longPress ? "accessibility-long-click" : "accessibility-click");
                    return result;
                }
            }
        }
        boolean ok = gestureTap(x, y, longPress);
        JSONObject result = new JSONObject();
        result.put("ok", ok);
        result.put("method", "gesture");
        result.put("x", x);
        result.put("y", y);
        return result;
    }

    private JSONObject handleInput(JSONObject payload) throws JSONException {
        String text = payload.optString("text", "");
        boolean enter = payload.optBoolean("enter", false);
        AccessibilityNodeInfo root = getRootInActiveWindow();
        AccessibilityNodeInfo target = findEditable(root, true);
        if (target == null) target = findEditable(root, false);
        JSONObject result = new JSONObject();
        if (target == null) {
            result.put("ok", false);
            result.put("error", "no editable node found");
            return result;
        }
        Bundle args = new Bundle();
        args.putCharSequence(AccessibilityNodeInfo.ACTION_ARGUMENT_SET_TEXT_CHARSEQUENCE, text);
        boolean ok = target.performAction(AccessibilityNodeInfo.ACTION_SET_TEXT, args);
        if (!ok) {
            target.performAction(AccessibilityNodeInfo.ACTION_FOCUS);
            ok = target.performAction(AccessibilityNodeInfo.ACTION_SET_TEXT, args);
        }
        boolean enterOk = false;
        if (ok && enter && Build.VERSION.SDK_INT >= Build.VERSION_CODES.R) {
            enterOk = target.performAction(
                    AccessibilityNodeInfo.AccessibilityAction.ACTION_IME_ENTER.getId());
        }
        result.put("ok", ok);
        result.put("method", "accessibility-set-text");
        result.put("enter", enterOk);
        return result;
    }

    private AccessibilityNodeInfo findEditable(AccessibilityNodeInfo node, boolean requireFocused) {
        if (node == null) return null;
        if (node.isEditable() && (!requireFocused || node.isFocused())) {
            return node;
        }
        int count = node.getChildCount();
        for (int i = 0; i < count; i++) {
            AccessibilityNodeInfo found = findEditable(node.getChild(i), requireFocused);
            if (found != null) return found;
        }
        return null;
    }

    private AccessibilityNodeInfo findNode(AccessibilityNodeInfo node, JSONObject selector) {
        if (node == null) return null;
        Rect bounds = new Rect();
        node.getBoundsInScreen(bounds);
        if (matchesSelector(node, bounds, selector)) {
            if (node.isClickable() || node.isLongClickable()) return node;
        }
        int count = node.getChildCount();
        for (int i = 0; i < count; i++) {
            AccessibilityNodeInfo found = findNode(node.getChild(i), selector);
            if (found != null) return found;
        }
        if (matchesSelector(node, bounds, selector)) return node;
        return null;
    }

    private boolean matchesSelector(AccessibilityNodeInfo node, Rect bounds, JSONObject selector) {
        JSONArray rawBounds = selector.optJSONArray("bounds");
        if (rawBounds != null && rawBounds.length() == 4) {
            int tolerance = 2;
            if (Math.abs(bounds.left - rawBounds.optInt(0)) > tolerance
                    || Math.abs(bounds.top - rawBounds.optInt(1)) > tolerance
                    || Math.abs(bounds.right - rawBounds.optInt(2)) > tolerance
                    || Math.abs(bounds.bottom - rawBounds.optInt(3)) > tolerance) {
                return false;
            }
        }
        String text = selector.optString("text", "");
        if (!text.isEmpty() && !text.equals(safe(node.getText()))) return false;
        String desc = selector.optString("desc", "");
        if (!desc.isEmpty() && !desc.equals(safe(node.getContentDescription()))) return false;
        String rid = selector.optString("resource_id", "");
        if (!rid.isEmpty() && !rid.equals(safe(node.getViewIdResourceName()))) return false;
        String cls = selector.optString("class", "");
        if (!cls.isEmpty() && !cls.equals(safe(node.getClassName()))) return false;
        return true;
    }

    private JSONObject handleSwipe(JSONObject payload) throws JSONException {
        int x1 = payload.optInt("x1", 0);
        int y1 = payload.optInt("y1", 0);
        int x2 = payload.optInt("x2", 0);
        int y2 = payload.optInt("y2", 0);
        int duration = Math.max(50, payload.optInt("duration_ms", 300));
        boolean ok = gestureSwipe(x1, y1, x2, y2, duration);
        JSONObject result = new JSONObject();
        result.put("ok", ok);
        result.put("method", "gesture");
        result.put("x1", x1);
        result.put("y1", y1);
        result.put("x2", x2);
        result.put("y2", y2);
        return result;
    }

    private boolean gestureTap(int x, int y, boolean longPress) {
        Path path = new Path();
        path.moveTo(x, y);
        long duration = longPress ? 650 : 60;
        GestureDescription.Builder builder = new GestureDescription.Builder();
        builder.addStroke(new GestureDescription.StrokeDescription(path, 0, duration));
        return dispatchGesture(builder.build(), null, null);
    }

    private boolean gestureSwipe(int x1, int y1, int x2, int y2, int durationMs) {
        Path path = new Path();
        path.moveTo(x1, y1);
        path.lineTo(x2, y2);
        GestureDescription.Builder builder = new GestureDescription.Builder();
        builder.addStroke(new GestureDescription.StrokeDescription(path, 0, durationMs));
        return dispatchGesture(builder.build(), null, null);
    }
}
