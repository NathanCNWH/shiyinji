package android.content.pm;
import android.os.Build;
import java.nio.file.Files;
import java.nio.file.Paths;
import java.util.Arrays;

public class PackageManager {
    public static final int GET_SIGNING_CERTIFICATES=0x8000000,GET_SIGNATURES=64;
    public static class NameNotFoundException extends Exception {}
    public PackageInfo installed,archive;
    public byte[] expected;
    public boolean allowed=true;
    public int inspected;
    private void flags(int value){
        if(value!=(Build.VERSION.SDK_INT>=28?GET_SIGNING_CERTIFICATES:GET_SIGNATURES))throw new AssertionError("wrong signer API");
    }
    public PackageInfo getPackageInfo(String name,int flags)throws NameNotFoundException {
        flags(flags);
        if(!installed.packageName.equals(name))throw new NameNotFoundException();
        return installed;
    }
    public PackageInfo getPackageArchiveInfo(String path,int flags){
        if(flags!=0)flags(flags);
        try{
            if(!Arrays.equals(expected,Files.readAllBytes(Paths.get(path))))throw new AssertionError("archive bytes");
        }catch(Exception e){throw new AssertionError(e);}
        inspected++;
        return archive;
    }
    public boolean canRequestPackageInstalls(){return allowed;}
}
