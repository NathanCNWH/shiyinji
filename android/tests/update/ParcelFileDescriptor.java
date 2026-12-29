package android.os;
import java.io.File;
import java.io.FileNotFoundException;
public final class ParcelFileDescriptor {
    public static final int MODE_READ_ONLY=0x10000000;
    public File file;
    public static ParcelFileDescriptor open(File f,int mode)throws FileNotFoundException{
        if(!f.isFile()||mode!=MODE_READ_ONLY)throw new FileNotFoundException();
        ParcelFileDescriptor d=new ParcelFileDescriptor();d.file=f;return d;
    }
}
