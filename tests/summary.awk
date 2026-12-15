# Reads Seed's flat numeric telemetry only. Never infer cache hits from lengths.
BEGIN {
    OFS = "\t"
    print "run","policy","answers","requests","reads","commands","prompt","hit","miss","completion","seconds","peak_prompt","last_prompt","withdrawn","compact"
}
FILENAME == ARGV[1] { scores[$1] = $4; next }
function finish(   i) {
    if (!run) return
    for (i in missing) sum[i] = "NA"
    if (!(run in scores) || !requests || broken) {
        print "incomplete run " run > "/dev/stderr"
        bad = 1
    }
    print run,mode,scores[run],requests,reads+0,commands+0,sum["prompt"],sum["hit"],sum["miss"],sum["completion"],sprintf("%.3f",sum["elapsed_us"]/1000000),peak,last,stale,compact
}
FNR == 1 {
    finish()
    delete sum; delete missing
    requests = reads = commands = peak = broken = stale = compact = 0
    filename = FILENAME
    sub(/^.*\//,"",filename)
    split(filename,f,"-")
    run=f[1]; mode=f[2]; sub(/\.log$/,"",mode)
}
/^\{"event":"tool"/ { if (/"name":"read_file"/) reads++; else if (/"name":"run_command"/) commands++; next }
/^\{"event":"request"/ {
    delete v
    gsub(/[{}"]/,"")
    n=split($0,fields,",")
    for (i=1; i<=n; i++) {
        split(fields[i],kv,":")
        v[kv[1]]=kv[2]
    }
    requests++
    if (v["response"] != "json" || v["request"] != requests || v["policy"] != mode) broken=1
    n=split("prompt completion hit miss elapsed_us",keys," ")
    for (i=1; i<=n; i++) {
        k=keys[i]
        if (v[k] ~ /^[0-9]+$/) sum[k]+=v[k]
        else missing[k]=1
    }
    if (v["prompt"]+0 > peak) peak=v["prompt"]+0
    last=v["prompt"]; stale=v["stale"]; compact=v["compacted"]
}
END { finish(); exit bad }
