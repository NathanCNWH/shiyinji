package android.content.pm;
public class SigningInfo {
    private final Signature[] signers;
    public SigningInfo(Signature[] s){signers=s;}
    public Signature[] getApkContentsSigners(){return signers;}
}
