package android.content;
import android.net.Uri;
public class Intent {
    public static final String ACTION_VIEW="android.intent.action.VIEW";
    public static final int FLAG_GRANT_READ_URI_PERMISSION=1;
    public final String action;
    public Uri data;
    public ClipData clip;
    public String mime;
    public int flags;
    public Intent(String action){this.action=action;}
    public Intent(String action,Uri uri){this(action);data=uri;}
    public Intent setDataAndType(Uri uri,String type){data=uri;mime=type;return this;}
    public void setClipData(ClipData c){clip=c;}
    public Intent addFlags(int f){flags|=f;return this;}
}
