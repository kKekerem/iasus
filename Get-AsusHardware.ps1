[CmdletBinding()]
param([switch]$GpuOnly)

$ErrorActionPreference = 'Stop'

$system = Get-CimInstance -ClassName Win32_ComputerSystem
$product = Get-CimInstance -ClassName Win32_ComputerSystemProduct
$modelLabels = @($system.Model, $system.SystemSKUNumber, $product.Name, $product.Version)
if ($system.Manufacturer -notmatch 'ASUS|ASUSTeK' -or
    -not ($modelLabels -match '(?<![A-Z0-9])(?:F|X)1502ZA(?![A-Z0-9])')) {
    throw 'Run this script on the ASUS Vivobook F1502ZA or X1502ZA.'
}

$bios = Get-CimInstance -ClassName Win32_BIOS
$processors = @(Get-CimInstance -ClassName Win32_Processor | Select-Object Name, NumberOfCores, NumberOfLogicalProcessors)
$memory = @(Get-CimInstance -ClassName Win32_PhysicalMemory | Select-Object DeviceLocator, Capacity, ConfiguredClockSpeed)

$edidBlocks = @{}
foreach ($block in Get-CimInstance -Namespace root/wmi -ClassName WmiMonitorRawEEdidV1Block -Filter 'Active = TRUE AND Id = 0' -ErrorAction SilentlyContinue) {
    $edidBlocks[$block.InstanceName] = $block.Content
}

$panels = @(foreach ($panel in Get-CimInstance -Namespace root/wmi -ClassName WmiMonitorConnectionParams -Filter 'Active = TRUE' -ErrorAction SilentlyContinue) {
    $panelInfo = [ordered]@{
        PanelId = ($panel.InstanceName -split '\\')[1]
        OutputTechnology = $panel.VideoOutputTechnology
    }

    $edid = $edidBlocks[$panel.InstanceName]
    if ($edid.Length -eq 128 -and [BitConverter]::ToString($edid, 0, 8) -eq '00-FF-FF-FF-FF-FF-FF-00') {
        $panelInfo['EdidVersion'] = '{0}.{1}' -f $edid[18], $edid[19]
        $depthCode = ($edid[20] -shr 4) -band 7
        if ($edid[18] -eq 1 -and $edid[19] -ge 4 -and ($edid[20] -band 128) -and $depthCode -in 1..6) {
            $panelInfo['EdidBitsPerColor'] = 4 + 2 * $depthCode
        }
    }

    $panelInfo
})

$devices = @(foreach ($device in Get-CimInstance -ClassName Win32_PnPEntity -Filter 'Present = TRUE') {
    if ($GpuOnly -and $device.PNPClass -notin @('Display', 'Monitor')) { continue }

    $hardwareIds = @($device.HardwareID | Where-Object { $_ })
    if (!$hardwareIds.Count) { continue }

    $compatibleIds = @($device.CompatibleID | Where-Object { $_ })
    $hasHardwareId = ($hardwareIds + $compatibleIds) -match '^(PCI|HDAUDIO|INTELAUDIO|MONITOR|USB)\\|^ACPI\\(?:ELAN|ASUE|ASUS|ETD|PNP0C50|SYNA|SYN)'
    $isRelevantClass = $device.PNPClass -in @('Display', 'Monitor', 'HIDClass', 'Keyboard', 'Mouse', 'Camera', 'Image')
    if (!$hasHardwareId -and !$isRelevantClass) { continue }

    $properties = @(Get-PnpDeviceProperty -InstanceId $device.PNPDeviceID `
        -KeyName 'DEVPKEY_Device_LocationPaths', 'DEVPKEY_Device_BiosDeviceName' -ErrorAction SilentlyContinue)

    [ordered]@{
        Name = $device.Name
        Class = $device.PNPClass
        HardwareIds = $hardwareIds
        CompatibleIds = $compatibleIds
        LocationPaths = @($properties | Where-Object KeyName -eq 'DEVPKEY_Device_LocationPaths' | ForEach-Object { $_.Data })
        AcpiName = ($properties | Where-Object KeyName -eq 'DEVPKEY_Device_BiosDeviceName' | Select-Object -First 1).Data
        ProblemCode = $device.ConfigManagerErrorCode
    }
})

$report = [ordered]@{
    Manufacturer = $system.Manufacturer
    Model = $system.Model
    Sku = $system.SystemSKUNumber
    ProductName = $product.Name
    ProductVersion = $product.Version
    BiosVersion = $bios.SMBIOSBIOSVersion
    Processors = $processors
    MemoryModules = $memory
    ActivePanels = $panels
    Devices = $devices
}

if (!$GpuOnly) {
    $report['Disks'] = @(Get-CimInstance -ClassName Win32_DiskDrive | Where-Object InterfaceType -ne 'USB' | Select-Object Model, InterfaceType, Size)
}

$report | ConvertTo-Json -Depth 6
