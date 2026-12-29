package android.content;
import android.net.Uri;
public class ClipData {
    public Uri value;
    public static ClipData newRawUri(String label,Uri uri){ClipData c=new ClipData();c.value=uri;return c;}
}
