package org.xpt;

import android.content.ContentResolver;
import android.content.ContentUris;
import android.content.Context;
import android.database.Cursor;
import android.graphics.Bitmap;
import android.graphics.BitmapFactory;
import android.net.Uri;
import android.os.Build;
import android.provider.MediaStore;

import com.google.zxing.BarcodeFormat;
import com.google.zxing.BinaryBitmap;
import com.google.zxing.DecodeHintType;
import com.google.zxing.LuminanceSource;
import com.google.zxing.MultiFormatReader;
import com.google.zxing.NotFoundException;
import com.google.zxing.RGBLuminanceSource;
import com.google.zxing.Result;
import com.google.zxing.common.GlobalHistogramBinarizer;
import com.google.zxing.common.HybridBinarizer;

import java.io.InputStream;
import java.util.ArrayList;
import java.util.Collections;
import java.util.EnumMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;

/**
 * Bundled offline QR code decoder for Android using ZXing core and MediaStore.
 * Never throws uncaught exceptions across JNI boundaries.
 */
public final class QrDecoder {
    private static final int MAX_DIM = 1600;

    private QrDecoder() {
    }

    public static boolean isAvailable() {
        try {
            Class.forName("com.google.zxing.MultiFormatReader");
            return true;
        } catch (Throwable t) {
            return false;
        }
    }

    public static String decodeFile(String path) {
        if (path == null || path.isEmpty()) {
            return null;
        }
        Bitmap bitmap = null;
        try {
            BitmapFactory.Options bounds = new BitmapFactory.Options();
            bounds.inJustDecodeBounds = true;
            BitmapFactory.decodeFile(path, bounds);
            if (bounds.outWidth <= 0 || bounds.outHeight <= 0) {
                return null;
            }
            BitmapFactory.Options opts = new BitmapFactory.Options();
            opts.inSampleSize = computeSampleSize(bounds.outWidth, bounds.outHeight, MAX_DIM);
            opts.inPreferredConfig = Bitmap.Config.ARGB_8888;
            bitmap = BitmapFactory.decodeFile(path, opts);
            return decodeBitmap(bitmap);
        } catch (Throwable t) {
            return null;
        } finally {
            if (bitmap != null && !bitmap.isRecycled()) {
                bitmap.recycle();
            }
        }
    }

    public static String decodeNewestScreenshot(Context context) {
        if (context == null) {
            return "ERR:Android context unavailable.";
        }
        ContentResolver resolver = context.getContentResolver();
        List<Uri> screenshots = new ArrayList<>();
        List<Uri> recentImages = new ArrayList<>();
        Cursor cursor = null;
        try {
            String[] projection;
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
                projection = new String[]{
                        MediaStore.Images.Media._ID,
                        MediaStore.Images.Media.DISPLAY_NAME,
                        MediaStore.Images.Media.RELATIVE_PATH
                };
            } else {
                projection = new String[]{
                        MediaStore.Images.Media._ID,
                        MediaStore.Images.Media.DISPLAY_NAME,
                        MediaStore.Images.Media.DATA
                };
            }
            cursor = resolver.query(
                    MediaStore.Images.Media.EXTERNAL_CONTENT_URI,
                    projection,
                    null,
                    null,
                    MediaStore.Images.Media.DATE_MODIFIED + " DESC"
            );
            if (cursor != null) {
                int idCol = cursor.getColumnIndex(MediaStore.Images.Media._ID);
                int nameCol = cursor.getColumnIndex(MediaStore.Images.Media.DISPLAY_NAME);
                int pathCol = Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q
                        ? cursor.getColumnIndex(MediaStore.Images.Media.RELATIVE_PATH)
                        : cursor.getColumnIndex(MediaStore.Images.Media.DATA);
                int scanned = 0;
                while (cursor.moveToNext() && scanned < 40) {
                    scanned++;
                    if (idCol < 0) {
                        break;
                    }
                    long id = cursor.getLong(idCol);
                    Uri uri = ContentUris.withAppendedId(
                            MediaStore.Images.Media.EXTERNAL_CONTENT_URI, id);
                    String name = nameCol >= 0 ? cursor.getString(nameCol) : "";
                    String folder = pathCol >= 0 ? cursor.getString(pathCol) : "";
                    String combined = ((name != null ? name : "") + " " + (folder != null ? folder : ""))
                            .toLowerCase(Locale.US);
                    if (combined.contains("screenshot") || combined.contains("screen_shot")
                            || combined.contains("screencap")) {
                        if (screenshots.size() < 5) {
                            screenshots.add(uri);
                        }
                    }
                    if (recentImages.size() < 3) {
                        recentImages.add(uri);
                    }
                }
            }
        } catch (SecurityException se) {
            return "ERR_PERM:Photos/Media permission denied. Allow Photos & Videos permission and retry.";
        } catch (Throwable t) {
            return "ERR:" + t.getMessage();
        } finally {
            if (cursor != null) {
                try {
                    cursor.close();
                } catch (Throwable ignored) {
                }
            }
        }

        List<Uri> candidates = !screenshots.isEmpty() ? screenshots : recentImages;
        if (candidates.isEmpty()) {
            return "NO_IMAGES";
        }

        String fallbackPayload = null;
        for (Uri uri : candidates) {
            String decoded = decodeUri(resolver, uri);
            if (decoded != null && !decoded.isEmpty()) {
                if (decoded.startsWith("WIFI:")) {
                    return "OK:" + decoded;
                }
                if (fallbackPayload == null) {
                    fallbackPayload = decoded;
                }
            }
        }
        if (fallbackPayload != null) {
            return "OK:" + fallbackPayload;
        }
        return "NO_QR";
    }

    private static String decodeUri(ContentResolver resolver, Uri uri) {
        Bitmap bitmap = null;
        try {
            BitmapFactory.Options bounds = new BitmapFactory.Options();
            bounds.inJustDecodeBounds = true;
            try (InputStream is = resolver.openInputStream(uri)) {
                if (is == null) {
                    return null;
                }
                BitmapFactory.decodeStream(is, null, bounds);
            }
            if (bounds.outWidth <= 0 || bounds.outHeight <= 0) {
                return null;
            }
            BitmapFactory.Options opts = new BitmapFactory.Options();
            opts.inSampleSize = computeSampleSize(bounds.outWidth, bounds.outHeight, MAX_DIM);
            opts.inPreferredConfig = Bitmap.Config.ARGB_8888;
            try (InputStream is = resolver.openInputStream(uri)) {
                if (is == null) {
                    return null;
                }
                bitmap = BitmapFactory.decodeStream(is, null, opts);
            }
            return decodeBitmap(bitmap);
        } catch (Throwable t) {
            return null;
        } finally {
            if (bitmap != null && !bitmap.isRecycled()) {
                bitmap.recycle();
            }
        }
    }

    private static int computeSampleSize(int width, int height, int maxDim) {
        int sample = 1;
        while ((width / sample) > maxDim || (height / sample) > maxDim) {
            sample *= 2;
        }
        return Math.max(1, sample);
    }

    private static String decodeBitmap(Bitmap bitmap) {
        if (bitmap == null) {
            return null;
        }
        int width = bitmap.getWidth();
        int height = bitmap.getHeight();
        if (width <= 0 || height <= 0) {
            return null;
        }
        int[] pixels = new int[width * height];
        bitmap.getPixels(pixels, 0, width, 0, 0, width, height);

        Map<DecodeHintType, Object> hints = new EnumMap<>(DecodeHintType.class);
        hints.put(DecodeHintType.TRY_HARDER, Boolean.TRUE);
        hints.put(DecodeHintType.POSSIBLE_FORMATS, Collections.singletonList(BarcodeFormat.QR_CODE));

        MultiFormatReader reader = new MultiFormatReader();
        reader.setHints(hints);

        LuminanceSource source = new RGBLuminanceSource(width, height, pixels);
        String result = tryDecode(reader, source);
        if (result != null) {
            return result;
        }
        // Retry with inverted luminance for dark-mode Android Wi-Fi QR screenshots.
        return tryDecode(reader, source.invert());
    }

    private static String tryDecode(MultiFormatReader reader, LuminanceSource source) {
        try {
            Result res = reader.decodeWithState(new BinaryBitmap(new HybridBinarizer(source)));
            if (res != null && res.getText() != null) {
                return res.getText();
            }
        } catch (NotFoundException ignored) {
        } catch (Throwable ignored) {
        } finally {
            reader.reset();
        }
        try {
            Result res = reader.decodeWithState(new BinaryBitmap(new GlobalHistogramBinarizer(source)));
            if (res != null && res.getText() != null) {
                return res.getText();
            }
        } catch (NotFoundException ignored) {
        } catch (Throwable ignored) {
        } finally {
            reader.reset();
        }
        return null;
    }
}
