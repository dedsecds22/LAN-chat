package hu.lanchat.lan_android;

import android.app.Activity;
import android.content.ContentResolver;
import android.content.Intent;
import android.database.Cursor;
import android.net.Uri;
import android.os.Handler;
import android.os.Looper;
import android.provider.OpenableColumns;

import androidx.annotation.NonNull;
import androidx.annotation.Nullable;

import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.util.HashMap;
import java.util.Map;
import java.util.UUID;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;

import io.flutter.embedding.engine.plugins.FlutterPlugin;
import io.flutter.embedding.engine.plugins.activity.ActivityAware;
import io.flutter.embedding.engine.plugins.activity.ActivityPluginBinding;
import io.flutter.plugin.common.MethodCall;
import io.flutter.plugin.common.MethodChannel;
import io.flutter.plugin.common.PluginRegistry;

public class LanAndroidPlugin implements FlutterPlugin, ActivityAware,
        MethodChannel.MethodCallHandler, PluginRegistry.ActivityResultListener {
    private static final int PICK_SOURCE = 48021;
    private static final int PICK_DESTINATION = 48022;
    private final ExecutorService io = Executors.newSingleThreadExecutor();
    private final Handler main = new Handler(Looper.getMainLooper());
    private final Map<String, InputStream> inputs = new HashMap<>();
    private final Map<String, OutputStream> outputs = new HashMap<>();
    private MethodChannel channel;
    private Activity activity;
    private ActivityPluginBinding activityBinding;
    private ContentResolver resolver;
    private MethodChannel.Result pending;
    private int pendingRequest;

    @Override
    public void onAttachedToEngine(@NonNull FlutterPluginBinding binding) {
        resolver = binding.getApplicationContext().getContentResolver();
        channel = new MethodChannel(binding.getBinaryMessenger(), "hu.lanchat.lan_android/files");
        channel.setMethodCallHandler(this);
    }

    @Override
    public void onDetachedFromEngine(@NonNull FlutterPluginBinding binding) {
        channel.setMethodCallHandler(null);
        io.execute(() -> {
            for (InputStream input : inputs.values()) {
                try { input.close(); } catch (IOException ignored) { android.util.Log.w("LANChat", "Input close failed", ignored); }
            }
            for (OutputStream output : outputs.values()) {
                try { output.close(); } catch (IOException ignored) { android.util.Log.w("LANChat", "Output close failed", ignored); }
            }
            inputs.clear();
            outputs.clear();
        });
        io.shutdown();
    }

    @Override
    public void onAttachedToActivity(@NonNull ActivityPluginBinding binding) {
        activityBinding = binding;
        activity = binding.getActivity();
        binding.addActivityResultListener(this);
    }

    @Override
    public void onDetachedFromActivityForConfigChanges() { detachActivity(false); }

    @Override
    public void onReattachedToActivityForConfigChanges(@NonNull ActivityPluginBinding binding) {
        onAttachedToActivity(binding);
    }

    @Override
    public void onDetachedFromActivity() { detachActivity(true); }

    private void detachActivity(boolean cancel) {
        if (activityBinding != null) activityBinding.removeActivityResultListener(this);
        activityBinding = null;
        activity = null;
        if (cancel && pending != null) {
            pending.error("activity_closed", "A fájlválasztó bezárult.", null);
            pending = null;
        }
    }

    @Override
    public void onMethodCall(@NonNull MethodCall call, @NonNull MethodChannel.Result result) {
        if (call.method.equals("pickSource") || call.method.equals("pickDestination")) {
            if (activity == null || pending != null) {
                result.error("picker_busy", "A fájlválasztó nem érhető el vagy már nyitva van.", null);
                return;
            }
            boolean source = call.method.equals("pickSource");
            Intent intent = new Intent(source ? Intent.ACTION_OPEN_DOCUMENT : Intent.ACTION_CREATE_DOCUMENT);
            intent.addCategory(Intent.CATEGORY_OPENABLE);
            intent.setType("*/*");
            if (!source) {
                String name = call.argument("name");
                if (name == null || name.isEmpty()) {
                    result.error("invalid_name", "Hiányzó fájlnév.", null);
                    return;
                }
                intent.putExtra(Intent.EXTRA_TITLE, name);
            }
            pending = result;
            pendingRequest = source ? PICK_SOURCE : PICK_DESTINATION;
            try {
                activity.startActivityForResult(intent, pendingRequest);
            } catch (RuntimeException error) {
                pending = null;
                result.error("picker_error", error.toString(), null);
            }
            return;
        }
        io.execute(() -> {
            try {
                Object value = perform(call);
                main.post(() -> result.success(value));
            } catch (Exception error) {
                main.post(() -> result.error("file_error", error.toString(), null));
            }
        });
    }

    private Object perform(MethodCall call) throws IOException {
        String id = call.argument("id");
        if (id == null) throw new IOException("Hiányzó fájlazonosító");
        switch (call.method) {
            case "read":
                InputStream input = inputs.get(id);
                Integer length = call.argument("length");
                if (input == null || length == null || length < 1 || length > 8192) {
                    throw new IOException("Érvénytelen olvasási kérés");
                }
                byte[] buffer = new byte[length];
                int count = input.read(buffer);
                if (count < 0) return new byte[0];
                return java.util.Arrays.copyOf(buffer, count);
            case "write":
                OutputStream output = outputs.get(id);
                byte[] data = call.argument("data");
                if (output == null || data == null || data.length > 8192) {
                    throw new IOException("Érvénytelen írási kérés");
                }
                output.write(data);
                return null;
            case "closeSource":
                InputStream source = inputs.remove(id);
                if (source != null) source.close();
                return null;
            case "closeDestination":
                OutputStream target = outputs.remove(id);
                if (target != null) target.close();
                return null;
            default:
                throw new IOException("Ismeretlen fájlművelet");
        }
    }

    @Override
    public boolean onActivityResult(int requestCode, int resultCode, @Nullable Intent data) {
        if (pending == null || requestCode != pendingRequest) return false;
        MethodChannel.Result result = pending;
        pending = null;
        if (resultCode != Activity.RESULT_OK || data == null || data.getData() == null) {
            result.success(null);
            return true;
        }
        Uri uri = data.getData();
        io.execute(() -> {
            try {
                Map<String, Object> metadata = new HashMap<>();
                String id = UUID.randomUUID().toString();
                if (requestCode == PICK_SOURCE) {
                    try (Cursor cursor = resolver.query(uri, new String[]{OpenableColumns.DISPLAY_NAME,
                            OpenableColumns.SIZE}, null, null, null)) {
                        if (cursor == null || !cursor.moveToFirst()) {
                            throw new IOException("A fájl adatai nem érhetők el");
                        }
                        int nameColumn = cursor.getColumnIndexOrThrow(OpenableColumns.DISPLAY_NAME);
                        int sizeColumn = cursor.getColumnIndexOrThrow(OpenableColumns.SIZE);
                        if (cursor.isNull(nameColumn) || cursor.isNull(sizeColumn)) {
                            throw new IOException("A fájl mérete nem állapítható meg");
                        }
                        metadata.put("name", cursor.getString(nameColumn));
                        metadata.put("size", cursor.getLong(sizeColumn));
                    }
                    InputStream input = resolver.openInputStream(uri);
                    if (input == null) throw new IOException("A fájl nem nyitható meg");
                    inputs.put(id, input);
                } else {
                    OutputStream output = resolver.openOutputStream(uri, "w");
                    if (output == null) throw new IOException("A dokumentum nem nyitható meg");
                    outputs.put(id, output);
                }
                metadata.put("id", id);
                main.post(() -> result.success(metadata));
            } catch (Exception error) {
                main.post(() -> result.error("file_error", error.toString(), null));
            }
        });
        return true;
    }
}
